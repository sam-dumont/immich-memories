"""What the film tests of somebody who walks on share: the month, and how a film is looked at.

Two videos made for this follow each other in a month of a few photos: a drawn figure walks past a
wall in both. The film is a whole `generate`, which finds the join itself. Only the models are
stand-ins: they look at the pictures they are given.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories.processing.drawn_joins import CARRY_ON
from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import HELD_PICTURES, HOME, LIBRARY, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice, make_film, with_ready
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
    light_of,
    share_of,
)
from tests.integration.features.real_editor import library_with_held
from tests.walking_figures import save_video, walk_past

_ASKED = (
    *("--start", "2025-03-01", "--end", "2025-03-31", "--include-photos"),
    *("--duration", "40", "--orientation", "portrait"),
)
# The film shows some seconds of each: the join needs room to move them inside their video.
_SECONDS = 24.0
_SIZE = (720, 1280)
_BRICK, _SNOW = (170, 120, 90), (200, 205, 215)
_CAPTION = "A child walks along a wall"
# WHY: the outline model and the face detector are downloads no test machine has. These find the
# figure by its colour, on the pictures the app reads from the videos.
_MODELS = (
    with_ready(CARRY_ON)
    + """
from immich_memories.analysis.runtime import walk_eyes as _walk_eyes
from tests.walking_figures import FindsTheFigure as _FindsTheFigure

_walk_eyes.WalkEyes.open = classmethod(lambda _cls, _model: _FindsTheFigure())
"""
)
# WHY: the fixture tier describes nothing. The bank answers as it does for a library a caption
# model has read.
_CAPTIONS = f"""
from dataclasses import replace as _replace

from immich_memories.store import asset_annotations as _annotations

_facts_for = _annotations.AssetAnnotationFactRepository.facts_for


def _described(self, asset_ids):
    batch = _facts_for(self, asset_ids)
    return _replace(
        batch,
        facts=tuple(
            _replace(row, description={_CAPTION!r}) if row.asset_id.startswith("walk-") else row
            for row in batch.facts
        ),
    )


_annotations.AssetAnnotationFactRepository.facts_for = _described
"""
_NOBODY_LOOKS = """
from immich_memories.analysis.dynamic import found_joins as _found_joins

_found_joins._FINDERS = {}
"""


def _video(key: str, day: str, thumbhash: str) -> Picture:
    return replace(
        HELD_PICTURES[0],
        asset_id=f"walk-{key}",
        filename=f"IMG_{key}.mp4",
        kind="video",
        taken_at=f"2025-{day}T10:00:00.000Z",
        caption=_CAPTION,
        scene=f"walk-{key}",
        place=HOME,
        is_favorite=False,
        # A child of the cast: which one it is, the app has to tell from this and the caption.
        people=("Kit",),
        thumbhash=thumbhash,
        drop_reason=None,
        width=_SIZE[0],
        height=_SIZE[1],
        size=_SIZE,
        seconds=_SECONDS,
    )


_WALKS = {
    _video("brick", "03-12", "CsgeKA=="): {"colour": _BRICK},
    _video("snow", "03-16", "yBQeKA=="): {"colour": _SNOW, "phase": 0.4, "place": (0.45, 0.3, 0.5)},
}

# The month's photos, some days before the two videos and some after.
_PHOTOS = tuple(
    replace(
        source,
        asset_id=f"march-{day}",
        filename=f"march-{day}.jpg",
        taken_at=f"2025-03-{day:02}T11:00:00.000Z",
        scene=f"march-{day}",
        source_id=source.asset_id,
        is_favorite=False,
        story_key=None,
        drop_reason=None,
    )
    for day, source in zip(
        (2, 4, 6, 8, 20, 22, 25, 28),
        [p for p in LIBRARY if not p.is_video and p.width >= 960][::9],
        strict=False,
    )
)


@contextmanager
def month_of_walks(
    asked: Sequence[Any],
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
) -> Iterator[FakeImmichServer]:
    """The month, with as many of the two videos starred as asked for: a star changes nothing.
    The videos named after that are HLG ones, and with `march` the photos have a gain map."""
    videos, stars, *hdr = asked
    root = tmp_path_factory.mktemp("walks")
    files = {}
    walks = [replace(one, is_favorite=n < stars) for n, one in enumerate(videos)]
    held = (*HELD_PICTURES, *_PHOTOS, *walks)
    with library_with_held(root / "immich", fake_immich, held) as server:
        for picture, walk in videos.items():
            frames = walk_past(_SECONDS, **walk)
            path = root / f"{picture.asset_id}.mp4"
            files[picture.asset_id] = save_video(path, frames, _SIZE, hlg=picture.asset_id in hdr)
            preview = Image.fromarray(frames[len(frames) // 2]).resize(_SIZE)
            preview.save(server._thumbnail_paths[picture.asset_id], quality=92)
        for photo in _PHOTOS if "march" in hdr else ():
            _add_gain_map(server.photo_paths[photo.asset_id])
        with server.serving(files):
            yield server


def _joins(film: FilmSlice) -> list:
    return [unit for unit in film.plan.units if unit.effect == CARRY_ON]


def _frames(film: FilmSlice, seconds: float = 60.0) -> np.ndarray:
    """The film's first seconds, thirty frames a second."""
    wide, high = 180, 320
    command = ["ffmpeg", "-v", "error", "-i", str(film.film), "-t", str(seconds)]
    command += ["-vf", f"fps=30,scale={wide}:{high}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    pixels = subprocess.run(command, capture_output=True, check=True).stdout
    return np.frombuffer(pixels, np.uint8).reshape(-1, high, wide, 3).astype(int)


def _wall(frame: np.ndarray, colour: tuple[int, int, int]) -> float:
    """How much of a frame is this wall."""
    return float((np.abs(frame - colour).max(-1) < 14).mean())


def _change(film: FilmSlice) -> tuple[np.ndarray, list[int]]:
    """The film's frames, and those that show both walls at once."""
    frames = _frames(film)
    both = [n for n, f in enumerate(frames) if min(_wall(f, _BRICK), _wall(f, _SNOW)) > 0.04]
    return frames, both


def _figures(frame: np.ndarray) -> list[np.ndarray]:
    """The boxes of the figures on a frame: left, top, wide, high."""
    red, green, blue = (frame[..., n] for n in range(3))
    figure = ((red > 150) & (blue > 150) & (green < 110)).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(figure)
    return [stats[n][:4] for n in range(1, count) if stats[n][4] > 150]


# How far a wall may be from its own colour, of 1024 codes.
_SAME = 12


def _wall_code(frame: np.ndarray) -> np.ndarray:
    """The colour of the wall at the top of the picture, where the figure never is."""
    return np.median(frame[:12].reshape(-1, 3), axis=0).astype(int)


def _least_light(frame: np.ndarray, colour: np.ndarray, transfer: str) -> float:
    """What the shade ahead of the change leaves of a wall's light, at its darkest."""
    same = np.abs(frame - colour)[..., 1:].max(axis=-1) <= 6
    light = light_of(frame[same], transfer) / light_of(np.array(colour), transfer)
    return float(np.percentile(light, 2))


def assert_keeps_its_light_and_colours_through_the_change(
    tmp_path: Path, library: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    env = outbound_trap.env() | HDR_OUTPUT
    film, plain = (
        make_film(tmp_path / name, library, *_ASKED, effects=_CAPTIONS + _MODELS + more, env=env)
        for name, more in (("film", ""), ("plain", _NOBODY_LOOKS))
    )

    assert [join.chosen for join in _joins(film)] == [("walk-brick", "walk-snow")]
    for one in (film, plain):
        if transfer == STANDARD:
            assert_standard(one.film)
        else:
            assert_hdr(one.film, transfer)
    order = [row["asset_id"] for row in film.cut["carriers"]]
    # In whole seconds, so the frame of the cut is looked for in the film that cuts straight.
    about = story_of(film.home, str(film.cut["__run_id__"]))[order.index("walk-snow")].at
    drawn, cut_straight = (frames_of(one.film, about - 2.0, 6.0) for one in (film, plain))
    tops = np.array([_wall_code(frame) for frame in cut_straight])
    cut = int(np.abs(np.diff(tops, axis=0)).max(axis=1)[30:-65].argmax()) + 31
    drawn, cut_straight = (frames[cut - 30 : cut + 60] for frames in (drawn, cut_straight))
    # The walls as the same film shows them without the join.
    brick, snow = _wall_code(cut_straight[5]), _wall_code(cut_straight[-5])
    seen = [(share_of(f, brick, _SAME), share_of(f, snow, _SAME)) for f in drawn]
    print("walls", brick, snow, [(round(a, 2), round(b, 2)) for a, b in seen])
    # Each frame is one wall, the other, or the two with a soft line between them: no third colour.
    assert min(a + b for a, b in seen) >= 0.4, seen
    assert abs(np.array(_wall_code(drawn[5])) - brick).max() <= 3
    assert abs(np.array(_wall_code(drawn[-5])) - snow).max() <= 3
    left = [
        _least_light(frame, brick, transfer)
        for frame, (a, _) in zip(drawn, seen, strict=True)
        if a > 0.1
    ]
    print("least light", [round(one, 2) for one in left])
    # The shade behind the person leaves 78 % of the light or more, in every kind of film. With PQ's
    # codes simply multiplied it left 66 %.
    assert min(left) >= 0.74, left
