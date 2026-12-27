"""How a shot goes into a card over the film's pictures, and how the next one comes out of it."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.card_joins import StandingWords, change_of_pictures, seen_behind
from immich_memories.processing.drawn_joins import (
    CARD_JOINS,
    DRAWN_JOINS,
    DrawnJoin,
    join_frames_around,
    played_join,
)
from immich_memories.processing.frame_planes import frame_planes
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_policy import CUT, DIP, FADE
from immich_memories.processing.join_spares import joins_on_cuts
from immich_memories.processing.soft_focus import DARKER, SOFTEST, soft_and_dark

_SIZE = _WIDTH, _HEIGHT = 160, 96
_LAYOUTS = {
    "yuv420p": (None, False),
    "yuv420p10": ("hlg", False),
    "p010": ("pq", True),
}


def _shot(layout: str, low: int, high: int) -> np.ndarray:
    """Upright stripes between two levels, given in eight bits, without a colour."""
    luma = np.tile(np.where(np.arange(_WIDTH) // 4 % 2, high, low), (_HEIGHT, 1))
    flat = np.concatenate([luma.ravel(), np.full(_WIDTH * _HEIGHT // 2, 128)])
    if layout == "yuv420p":
        return flat.astype(np.uint8)
    return (flat * (256 if layout == "p010" else 4)).astype(np.uint16)


def _card(shot: np.ndarray, layout: str, words: StandingWords | None = None) -> np.ndarray:
    """What a card's file shows: the shot at its softest and darkest, and its words on it."""
    transfer, semi_planar = _LAYOUTS[layout]
    card = np.empty_like(shot)
    soft_and_dark(shot, card, _SIZE, SOFTEST, DARKER, transfer, semi_planar)
    if words is not None:
        on = words.on(Canvas(*_SIZE, 30.0, semi_planar, transfer))
        for plane, (cover, colour) in zip(frame_planes(card, *_SIZE, semi_planar), on, strict=True):
            plane[...] = plane * (1 - cover) + colour
    return card


def _words(letter: bool = False) -> StandingWords:
    """A white block in the middle of the frame, or nothing to read."""
    plate = np.zeros((10, 40, 4), np.uint8)
    if letter:
        plate[:] = 255
    return StandingWords(plate, (60, 40))


def _options(words: StandingWords | None = None) -> dict:
    return {"words": words or _words()}


def _played(
    effect: str, before: np.ndarray, after: np.ndarray, layout: str, words=None
) -> list[np.ndarray]:
    transfer, semi_planar = _LAYOUTS[layout]
    join = played_join(
        DrawnJoin(effect, "x", _options(words)), Canvas(*_SIZE, 30.0, semi_planar, transfer)
    )
    return [
        join.draw(before, after, index, np.empty_like(before)).copy()
        for index in range(join.before + join.after)
    ]


def _luma(frame: np.ndarray, layout: str) -> np.ndarray:
    plane = frame_planes(frame, *_SIZE, layout == "p010")[0].astype(float)
    return plane / {"p010": 256, "yuv420p10": 4}.get(layout, 1)


@pytest.mark.parametrize("layout", _LAYOUTS)
@pytest.mark.parametrize("effect", sorted(CARD_JOINS))
def test_a_shot_meets_its_card_in_the_same_blur(effect: str, layout: str) -> None:
    shot = _shot(layout, 60, 120)
    card = _card(shot, layout)
    into = effect == "into_card"

    frames = _played(effect, shot if into else card, card if into else shot, layout)
    if not into:
        frames.reverse()

    seen = [_luma(frame, layout) for frame in frames]
    sharp, soft = _luma(shot, layout), _luma(card, layout)
    # From the shot to the card without a step on the way, and no brighter or darker than either.
    assert np.abs(seen[0] - sharp).mean() < 0.02 * sharp.mean()
    assert np.abs(seen[-1] - soft).mean() < 1
    steps = [np.abs(b - a).mean() for a, b in zip(seen, seen[1:], strict=False)]
    assert max(steps) < 0.4 * np.abs(soft - sharp).mean()
    contrast = [frame.std() for frame in seen]
    assert all(b <= a + 0.5 for a, b in zip(contrast, contrast[1:], strict=False))
    chroma = np.concatenate([frame[_WIDTH * _HEIGHT :] for frame in frames])
    assert np.ptp(chroma) <= (128 if layout == "p010" else 1)


@pytest.mark.parametrize("effect", sorted(CARD_JOINS))
def test_the_words_come_and_go_while_the_picture_is_out_of_focus(effect: str) -> None:
    shot, words = _shot("yuv420p", 60, 120), _words(letter=True)
    card = _card(shot, "yuv420p", words)
    into = effect == "into_card"

    frames = _played(effect, shot if into else card, card if into else shot, "yuv420p", words)
    if not into:
        frames.reverse()

    seen = [_luma(frame, "yuv420p") for frame in frames]
    letters = [float(frame[45, 62:98].mean()) for frame in seen]
    rising = letters[next(i for i, level in enumerate(letters) if level > 130) :]
    assert rising == sorted(rising) and rising[-1] > 225
    # The other shot is still sharp when there is no word on it yet.
    assert seen[1][45].std() > 0.8 * _luma(shot, "yuv420p")[45].std()


def test_a_card_shows_each_shot_until_the_other_ones_blur_has_taken_its_place() -> None:
    assert seen_behind(2.0, 30) == (41, 42)  # the first shot's frames, then the second one's
    leaving, coming = seen_behind(2.0, 30)
    change = [change_of_pictures(frame, 60) for frame in range(60)]
    assert change[60 - coming] == 0 and change[leaving] == 1
    assert change == sorted(change) and 0 < change[29] < 1


def test_words_have_their_colours_in_every_layout() -> None:
    plate = np.zeros((20, 40, 4), np.uint8)
    plate[..., 0] = plate[..., 3] = 255
    want = {"yuv420p": (63, 102, 240), "yuv420p10": (294, 387, 960), "p010": (294, 387, 960)}
    for layout, levels in want.items():
        transfer, semi_planar = _LAYOUTS[layout]
        black = _shot(layout, 16, 16)
        frame = _card(black, layout, StandingWords(plate, (60, 40)))
        planes = frame_planes(frame, *_SIZE, semi_planar)
        chroma = [planes[1][..., 0], planes[1][..., 1]] if semi_planar else planes[1:]
        unit = 64 if semi_planar else 1
        seen = [planes[0][50, 80] / unit, *(plane[25, 40] / unit for plane in chroma)]
        assert np.allclose(seen, levels, atol=6), layout


def test_a_cards_join_takes_the_place_of_a_dip_and_the_films_own_do_not() -> None:
    def places(effect: str, kind: str) -> list[DrawnJoin | None]:
        join = DrawnJoin(effect, "b", _options())
        clips = [
            AssemblyClip(Path("a.mp4"), 3.0, asset_id="a", drawn_join=join),
            AssemblyClip(Path("b.mp4"), 3.0, asset_id="b"),
        ]
        return joins_on_cuts(clips, [kind], 30, 15)

    for effect in CARD_JOINS:
        assert places(effect, CUT)[0] and places(effect, DIP)[0]
        assert places(effect, FADE) == [None]
    for effect in DRAWN_JOINS:
        assert places(effect, CUT)[0]
        assert places(effect, DIP) == [None]


@pytest.mark.parametrize("fps", [24, 25, 30, 50, 60])
@pytest.mark.parametrize("seconds", [1.0, 1.5, 2.0, 3.0])
def test_both_joins_of_a_card_fit_on_it(seconds: float, fps: int) -> None:
    _, after = join_frames_around("into_card", fps)
    before, _ = join_frames_around("out_of_card", fps)
    assert after + before <= int(seconds * fps)
