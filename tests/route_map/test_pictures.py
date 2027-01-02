"""Pictures that stand on the map where they were taken, while the marker waits."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.block import Block, Row
from immich_memories.route_map.journey import Moment, Ride, Wait
from immich_memories.route_map.pace import (
    MAP_SECONDS,
    PICTURE_STANDS_SECONDS,
    READ_SECONDS,
    WAIT_SECONDS,
)
from immich_memories.route_map.painter import Painter, Said
from tests.route_map.scenes import across, loop, on_even_ground

SHAPES = {"wide": (1280, 720), "upright": (720, 1280), "square": (720, 720)}
PINK = (240, 20, 200)
SAID = Said([Row(total="12 km"), Row(total="+640 m")], "From open data")


def _map(size, way, *shares, aspect=1.5, follows=False, seed=7):
    """A map with a picture taken at each of these shares of the way, or without any."""

    def room(corner):
        return Block(SAID.rows, way.length, size, corner).box

    pixels = np.full((600, round(600 * aspect), 3), PINK, np.uint8)
    waits = [Wait(share * way.length, WAIT_SECONDS, pixels) for share in shares]
    seconds = MAP_SECONDS + len(waits) * WAIT_SECONDS
    moment = Moment(0.0, way.length, seconds, seed=seed, follows=follows, waits=waits)
    ground = on_even_ground(
        way, lambda style, at: Ride(way, moment, style, size, 30, at, room_for=room)
    )
    return Painter(ground.ride, ground.terrain, SAID)


def _ride(way, moment):
    return on_even_ground(
        way, lambda style, at: Ride(way, moment, style, SHAPES["wide"], 30, at)
    ).ride


def _pink(frame):
    return np.abs(frame.astype(int) - PINK).max(axis=2) < 12


def _seen(one):
    """The share of the frame the picture takes on every fifth frame."""
    return [float(_pink(one.frame(n)).mean()) for n in range(0, len(one), 5)]


def _since(one):
    return [since for _, since in one.ride.waits]


def _middle(one, number=0):
    return round((_since(one)[number] + WAIT_SECONDS / 2) * 30)


@pytest.mark.parametrize("size", SHAPES.values(), ids=SHAPES)
@pytest.mark.parametrize("aspect", [1.5, 0.75, 1.0])
@pytest.mark.parametrize("share", [0.02, 0.4, 0.95])
def test_a_picture_stands_still_long_enough_to_be_looked_at_wherever_it_was_taken(
    size, aspect, share
):
    one = _map(size, loop(), share, aspect=aspect)
    seen = np.array(_seen(one))
    stands = seen > 0.99 * seen.max()
    assert stands.sum() * 5 / 30 >= PICTURE_STANDS_SECONDS - 5 / 30
    # People on it can be told: half of the short side, as a square.
    assert np.sqrt(seen.max() * size[0] * size[1]) > 0.5 * min(size)
    # It has gone before the totals of the whole way come.
    assert seen[0] == 0 and seen[int(one.ride.rests * 30 / 5) + 1 :].max() == 0


@pytest.mark.parametrize("follows", [False, True], ids=["still", "follows"])
@pytest.mark.parametrize("size", SHAPES.values(), ids=SHAPES)
def test_it_never_lies_on_the_marker_or_the_words(size, follows):
    one = _map(size, across(), 0.93, follows=follows)
    assert one.ride.follows == follows and not one.without_room
    whole = _pink(one.frame(_middle(one)))
    assert whole.any()
    block = one._block.box
    assert not whole[int(block.top) : int(block.bottom), int(block.left) : int(block.right)].any()
    x, y = map(round, one._prints[0].spot)
    assert not whole[max(0, y - 10) : y + 10, max(0, x - 10) : x + 10].any()


@pytest.mark.parametrize("follows", [False, True], ids=["still", "follows"])
def test_the_marker_and_the_view_wait_and_the_ride_is_no_faster_for_it(follows):
    wide = SHAPES["wide"]
    one, plain = (_map(wide, across(), *at, follows=follows) for at in ([0.93], []))
    ride, [since] = one.ride, _since(one)
    first, last = (round((since + at) * 30) for at in (0.3, WAIT_SECONDS - 0.3))
    assert np.ptp(ride.along[first:last]) == 0
    assert len(set(ride.poses[first:last])) == 1
    assert len(one) - len(plain) == round(WAIT_SECONDS * 30)
    # Never faster than on the map without a picture, and not one jump.
    assert np.diff(ride.along).max() <= np.diff(plain.ride.along).max() * 1.001
    assert ride.along[0] == plain.ride.along[0] and ride.along[-1] == plain.ride.along[-1]


def test_one_too_long_for_an_upright_film_is_told_to_have_no_room():
    assert _map(SHAPES["upright"], loop(), 0.4, aspect=2.8).without_room
    assert not _map(SHAPES["wide"], loop(), 0.4, aspect=2.8).without_room


def test_two_and_three_come_one_after_the_other_each_with_its_own_time():
    one = _map(SHAPES["wide"], loop(), 0.2, 0.4, 0.8)
    assert not one.without_room
    seen = np.array(_seen(one)) > 0
    comes = np.flatnonzero(np.diff(seen.astype(int)) == 1)
    assert len(comes) == 3
    assert np.diff(_since(one)).min() >= WAIT_SECONDS + 0.5
    for number, share in enumerate((0.2, 0.4, 0.8)):
        there = one.ride.along[_middle(one, number)] / one.ride.course.length
        assert there == pytest.approx(share, abs=0.05)


def test_what_is_told_is_read_before_anything_else_comes():
    way = loop()
    waits = [Wait(0.4 * way.length, READ_SECONDS, tells="a climb")]
    waits.append(Wait(0.42 * way.length, WAIT_SECONDS, np.full((600, 900, 3), PINK, np.uint8)))
    seconds = MAP_SECONDS + READ_SECONDS + WAIT_SECONDS
    moment = Moment(0.0, way.length, seconds, seed=7, waits=waits)
    ride = _ride(way, moment)
    [read, shown] = [since for _, since in ride.waits]
    assert shown - read >= READ_SECONDS + 0.5
    # The whole of it stands still at the end for as long as on a map without stops.
    assert ride.arrives - ride.rests == pytest.approx(MAP_SECONDS - 10.5)


def test_a_view_from_behind_leaves_out_what_was_told_before_it_sets_off():
    way = across()
    moment = Moment(0.0, way.length, MAP_SECONDS + READ_SECONDS, seed=7, follows=True)
    waits = [Wait(0.1 * way.length, READ_SECONDS, tells="a climb")]
    ride, plain = (_ride(way, each) for each in (replace(moment, waits=waits), moment))
    assert ride.follows and not ride.waits and len(ride.poses) == len(plain.poses) == ride.frames


def test_a_view_that_never_passes_the_place_is_not_taken():
    one = _map(SHAPES["wide"], across(), 0.2, follows=True)
    assert not one.ride.follows and not one.without_room


def test_it_grows_out_of_its_place_and_goes_back_there():
    one = _map(SHAPES["wide"], loop(), 0.6)
    for at in (0.1, WAIT_SECONDS - 0.1):
        down, right = np.nonzero(_pink(one.frame(round((_since(one)[0] + at) * 30))))
        assert np.hypot(*np.subtract((right.mean(), down.mean()), one._prints[0].spot)) < 40


def test_before_and_after_the_wait_the_map_is_the_one_without_it():
    one, plain = _map(SHAPES["wide"], loop(), 0.5), _map(SHAPES["wide"], loop())
    later = round(WAIT_SECONDS * 30)
    for number in (15, 60, round(plain.ride.rests * 30) + 20, len(plain) - 5):
        after = later if number > 100 else 0
        assert np.array_equal(one.frame(number + after), plain.frame(number))


def test_the_seed_says_how_it_leans():
    wide = SHAPES["wide"]
    leans = {_map(wide, loop(), 0.2, seed=seed)._prints[0].lean for seed in (1, 1, 2, 3)}
    assert len(leans) == 3
