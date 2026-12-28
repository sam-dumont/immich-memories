"""Where two videos of one person can meet: the same step, from the same side, at one place."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.analysis.clips.walks import (
    Somebody,
    Walk,
    followed,
    meetings,
    place_for,
    step_shape,
)

RATE = 7.5


def _step(phase):
    """Somebody walking: a body, and legs that open and close."""
    step = np.zeros((80, 64), bool)
    step[:50, 22:42] = True
    open_by = round(10 * abs(np.sin(phase)))
    step[50:, 24 - open_by : 30 - open_by] = step[50:, 34 + open_by : 40 + open_by] = True
    return step


def _one(x=0.5, y=0.5, high=0.4, phase=0.0, looks=None, sure=0.9):
    box = np.array([x - high / 5, y - high / 2, x + high / 5, y + high / 2])
    return Somebody(sure, box, _step(phase), looks)


def _walk(seconds=6.0, start=0.0, **about):
    return Walk(
        RATE, tuple(_one(phase=start + 0.7 * n, **about) for n in range(round(seconds * RATE)))
    )


def test_they_meet_in_the_same_step():
    before, after = _walk(), _walk(start=2 * 0.7)
    standing = Walk(RATE, (_one(phase=1.5),) * 45)

    found = meetings(before, after)

    for met in found[:5]:
        # Two samples ahead in the second video; legs look the same again after half a turn.
        apart = 0.7 * (round((met.after - met.before) * RATE) + 2)
        assert abs(np.sin(apart)) < 0.35
    assert found[0].worth > meetings(before, standing)[0].worth + 0.03


def test_the_same_side_is_better_than_the_face_and_the_back_or_left_and_right():
    left, right, front, behind = (_walk(looks=looks) for looks in (-0.2, 0.2, 0.0, None))

    same, mirrored = meetings(left, left)[0].worth, meetings(left, right)[0].worth
    back, turned = meetings(behind, behind)[0].worth, meetings(front, behind)[0].worth

    assert mirrored < same - 0.2 and turned < back - 0.2


def test_somebody_who_leaves_the_picture_right_before_the_cut_is_no_meeting():
    steady = _walk(4.0)
    late = Walk(RATE, (*(_one(x=0.02) for _ in range(12)), *steady.seen[:12]))

    assert meetings(steady, steady)
    assert not meetings(late, steady)


def test_they_stay_in_the_picture_for_as_long_as_the_film_shows_it():
    """Somebody who walks on and is gone before the shot ends leaves an empty scene."""
    whole = _walk(8.0)
    goes = Walk(RATE, (*whole.seen[:30], *(None,) * 30))

    short, long = (meetings(whole, goes, shows=seconds) for seconds in (2.0, 3.5))

    assert short and max(met.after for met in short) <= 2.3
    assert long and max(met.after for met in long) <= 0.9


def test_both_people_end_up_at_one_spot_and_one_size():
    first, second = _one(x=0.4, high=0.4), _one(x=0.6, y=0.55, high=0.46)

    place = place_for(first, second)

    assert place is not None
    assert place.zooms[0] * first.high == pytest.approx(place.zooms[1] * second.high)
    for zoom, one in zip(place.zooms, (first, second), strict=True):
        corner = np.array(place.spot) - zoom * one.middle
        assert (corner <= 1e-6).all() and (corner + zoom >= 1 - 1e-6).all()


@pytest.mark.parametrize(("height", "meets"), [(0.6, True), (0.9, False), (1.8, False)])
def test_nobody_of_their_size_may_be_beside_them(height, meets):
    """Only one of two riders would be carried over. Somebody small in the distance may stay."""
    one = _walk()
    other = replace(one, beside=dict.fromkeys(range(len(one.seen)), height))

    assert bool(meetings(one, one)) and bool(meetings(other, one)) is meets
    assert bool(meetings(one, other)) is meets


def test_the_tallest_other_one_is_kept_and_one_body_found_twice_is_nobody_else():
    child, twice, far = _one(), _one(x=0.51), _one(x=0.1, high=0.1)
    alone = followed([[child, twice]] * 3, 7.5)
    walk = followed([[child, twice], [child, far], [child, far, twice]], 7.5)

    assert not alone.beside and walk.beside == pytest.approx({1: 0.25, 2: 0.25})


def test_there_is_no_place_for_somebody_at_opposite_edges():
    assert place_for(_one(x=0.1), _one(x=0.9)) is None
    assert not meetings(_walk(x=0.12), _walk(x=0.88))


def test_somebody_else_who_passes_is_not_followed():
    passing = [_one(x=0.1 + 0.02 * n, high=0.25) for n in range(40)]
    walked = _walk(40 / RATE)
    pictures = [[one, other] for one, other in zip(passing, walked.seen, strict=True)]
    # For half a second only the one passing is seen.
    pictures[10:13] = [[one] for one in passing[10:13]]

    walk = followed(pictures, RATE)

    assert [one is None for one in walk.seen] == [10 <= n < 13 for n in range(40)]
    assert all(one is None or one.high == pytest.approx(0.4) for one in walk.seen)


def test_a_video_with_nobody_meets_nothing():
    empty = followed([[] for _ in range(40)], RATE)

    assert empty.seconds == pytest.approx(40 / RATE)
    assert meetings(empty, _walk()) == [] == meetings(_walk(), empty)


def test_an_outline_is_laid_with_the_head_on_top_whatever_the_picture():
    mask = np.full((78, 78), -9.0, np.float32)
    mask[20:60, 30:40] = 9.0
    box = np.array([30, 20, 40, 60]) / 78

    laid = step_shape(mask, box, 9 / 16)

    rows, columns = np.nonzero(laid)
    assert rows.min() <= 1 and rows.max() >= 78
    assert columns.mean() == pytest.approx(31.5, abs=1)
    # A quarter as wide as high on the square grid, and the picture is 9 wide for 16 high.
    assert np.ptp(columns) + 1 == pytest.approx(80 / 4 * 9 / 16, abs=2)
