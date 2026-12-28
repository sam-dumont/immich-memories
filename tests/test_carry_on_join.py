"""One person walks on into the next video: where both pictures lie, and which spot changes when."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    DrawnJoin,
    played_join,
)
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_carry_on import packed_outline
from tests.integration.features.hdr_films import HLG, PQ, STANDARD, light_of

SIZE = (180, 320)
OLD, NEW = (190, 60, 40), (40, 70, 190)
FULL = packed_outline(np.ones((64, 64)))


def _person(*places):
    """Somebody a third of the picture high, their middle at these places: (when, x, y)."""
    return {
        "boxes": [[at, x - 0.08, y - 0.17, x + 0.08, y + 0.17] for at, x, y in places],
        "outlines": [[at, FULL] for at, *_ in places],
    }


STILL = _person((-40, 0.5, 0.6), (60, 0.5, 0.6))
PLAIN = {"before": STILL, "after": STILL, "zooms": (1.0, 1.0), "spot": (0.5, 0.6)}


def _join(options, size=SIZE, **canvas):
    return played_join(DrawnJoin(CARRY_ON, "next", options), Canvas(*size, 30.0, **canvas))


def _frame(options, at, before=None, after=None):
    join = _join(options)
    old, new = (np.full((SIZE[1], SIZE[0], 3), colour, np.uint8) for colour in (OLD, NEW))
    before, after = old if before is None else before, new if after is None else after
    return join.draw(before, after, at + join.before, np.empty_like(old)).copy()


def _is_new(frame):
    return np.abs(frame.astype(int) - NEW).max(-1) < 30


def _spotted(x, y):
    """A picture with one bright square where the person's middle is."""
    picture = np.zeros((SIZE[1], SIZE[0], 3), np.uint8)
    middle = round(x * SIZE[0]), round(y * SIZE[1])
    cv2.rectangle(
        picture, tuple(n - 6 for n in middle), tuple(n + 6 for n in middle), (255,) * 3, -1
    )
    return picture


def _middle(frame):
    rows, columns = np.nonzero(frame[..., 1] > 128)
    return (columns.mean() + 0.5) / SIZE[0], (rows.mean() + 0.5) / SIZE[1]


def test_the_change_starts_at_the_feet_and_the_far_end_comes_last():
    frames = {at: _is_new(_frame(PLAIN, at)) for at in range(-8, 28)}
    feet, head, side, far = (
        next(at for at, new in frames.items() if new[row, column])
        for row, column in ((244, 90), (142, 90), (300, 10), (6, 90))
    )

    assert not frames[-6].any() and frames[25].all()
    assert feet < head < far and feet < side < far


def test_the_far_background_changes_as_one_whatever_is_on_it():
    leaves = np.random.default_rng(5).integers(0, 255, (320, 180, 1), np.uint8)
    leaves = cv2.resize(cv2.resize(leaves, (30, 54)), SIZE)[..., None].repeat(3, 2)
    old = np.full((320, 180, 3), OLD, np.uint8)

    for at in range(14, 26):
        frame = _frame(PLAIN, at, old, leaves).astype(float)
        moved = np.abs(frame - old).sum(-1)
        share = moved[:12] / np.maximum(np.abs(leaves.astype(float) - old).sum(-1)[:12], 1)
        # The shade ahead of the change is the only thing that may tell two columns apart.
        assert (share.max(1) - share.min(1)).max() < 0.35


def test_both_people_stand_at_one_place_when_the_shots_cut():
    options = {
        "before": _person((-40, 0.4, 0.55), (60, 0.4, 0.55)),
        "after": _person((-40, 0.5, 0.6), (60, 0.5, 0.6)),
        "zooms": (1.3, 1.0),
        "spot": (0.5, 0.6),
    }
    old = _frame(options, -7, _spotted(0.4, 0.55))
    new = _frame(options, 30, after=_spotted(0.5, 0.6))

    assert _middle(old) == pytest.approx((0.5, 0.6), abs=0.01)
    assert _middle(new) == pytest.approx((0.5, 0.6), abs=0.01)


def test_the_first_shot_starts_as_it_is_and_the_next_one_ends_as_it_is():
    options = {**PLAIN, "zooms": (1.3, 1.2)}
    join = _join(options)
    noise = np.random.default_rng(3).integers(0, 255, (320, 180, 3), np.uint8)

    first = join.draw(noise, noise * 0, 0, np.empty_like(noise))
    last = join.draw(noise * 0, noise, join.before + join.after - 1, np.empty_like(noise))

    assert np.array_equal(first, noise)
    assert np.abs(last.astype(int) - noise).max() <= 3


@pytest.mark.parametrize(
    "damaged",
    [
        {"zooms": (0.8, 1.0)},
        {"before": {"boxes": [[0, 0, 0, 1, 1]], "outlines": [[0, FULL]]}},
        {"after": {**STILL, "outlines": [[0, "not an outline"], [9, FULL]]}},
        {"spot": None},
    ],
)
def test_marks_that_make_no_sense_leave_a_plain_cut(damaged):
    assert _join({**PLAIN, **damaged}) is None


@pytest.mark.parametrize(("kind", "semi_planar"), [(np.uint8, False), (np.uint16, True)])
def test_it_draws_on_the_frames_a_film_is_made_of(kind, semi_planar):
    levels = (np.iinfo(kind).max // 4, np.iinfo(kind).max // 2)
    old, new = (np.full(SIZE[0] * SIZE[1] * 3 // 2, level, kind) for level in levels)
    options = {**PLAIN, "zooms": (1.2, 1.1)}
    join = _join(options, semi_planar=semi_planar)

    drawn = join.draw(old, new, join.before + 5, np.empty_like(old))

    luma, chroma = drawn[: SIZE[0] * SIZE[1]].reshape(SIZE[1], SIZE[0]), drawn[SIZE[0] * SIZE[1] :]
    assert drawn.dtype == kind
    assert abs(int(luma[250, 90]) - levels[1]) <= 1 and abs(int(luma[6, 90]) - levels[0]) <= 1
    assert abs(int(chroma[0]) - levels[0]) <= 1


@pytest.mark.parametrize(("black", "kind"), [(16, np.uint8), (64 << 6, np.uint16)])
def test_the_shade_leaves_black_as_it_is(black, kind):
    """The shade ahead of the change darkens what is light. Black has nothing to give."""
    join = _join(PLAIN, semi_planar=kind is np.uint16)
    size = SIZE[0] * SIZE[1]
    old = np.full(size * 3 // 2, black, kind)
    old[size:] = np.iinfo(kind).max // 2 + 1
    new = old.copy()
    new[:size] *= 4

    darkest = min(
        int(join.draw(old, new, at, np.empty_like(old))[:size].min())
        for at in range(join.before - 5, join.before + 25)
    )

    assert darkest == black


def _least_light(transfer, code):
    """What the shade ahead of the change leaves of a grey's light, at its darkest."""
    names = {PQ: "pq", HLG: "hlg", STANDARD: None}
    join = _join(PLAIN, semi_planar=True, transfer=names[transfer])
    size = SIZE[0] * SIZE[1]
    grey = np.full(size * 3 // 2, 512 << 6, np.uint16)
    grey[:size] = code << 6
    darkest = min(
        int(join.draw(grey, grey, at, np.empty_like(grey))[:size].min()) >> 6
        for at in range(join.before - 5, join.before + 25)
    )
    dark, light = (light_of(np.array([luma, 512, 512]), transfer) for luma in (darkest, code))
    return float(dark / light)


def test_the_shade_takes_as_much_light_in_every_kind_of_film():
    # A grey of about 40 nits in each.
    standard = _least_light(STANDARD, 510)
    assert 0.6 < standard < 0.85
    assert _least_light(HLG, 461) == pytest.approx(standard, abs=0.03)
    assert _least_light(PQ, 431) == pytest.approx(standard, abs=0.03)
