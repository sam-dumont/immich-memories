"""Where the marker and the camera are on every frame of a map."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

import numpy as np
import pytest

from immich_memories.route_map.journey import Moment, Ride
from immich_memories.route_map.pace import MAP_SECONDS
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.terrain import PLAINS, Terrain, Tone, style_for
from immich_memories.route_map.view import Above, Lens, Pose, Tilted
from immich_memories.titles.map_look import BLUE
from immich_memories.titles.map_pins import Box
from tests.route_map.scenes import across, course, drawn, loop, shaky

COURSE = course(40)
# How a country with high and low in it is drawn.
HILLS = style_for(Tone(0.0, 2_000.0), BLUE)
SIZES = [(1920, 1080), (1080, 1920), (1080, 1080)]


def flat(x, _y):
    return np.zeros(np.shape(np.atleast_1d(x)))


def ride(
    starts=0.5,
    ends=0.9,
    *,
    on=COURSE,
    size=(1920, 1080),
    style=PLAINS,
    height_at=flat,
    closest=(),
    room_for=lambda _corner: None,
    **more,
):
    moment = Moment(starts * on.length, ends * on.length, **({"seconds": MAP_SECONDS} | more))
    return Ride(on, moment, style, size, 30, height_at, *closest, room_for=room_for)


def seen(one, number, along):
    """Where places of the way are on a frame, as shares of its width and height."""
    x, y = one.course.at(np.atleast_1d(along))
    at, _ = Lens(one.poses[number]).place(x, y, np.zeros(len(x)))
    return at / (one.poses[0].width, one.poses[0].height)


def test_the_marker_rides_between_the_two_flights_and_never_goes_back():
    one = ride()

    # A second and a half in, seven and a half of riding, four and a half of standing, and out.
    assert (one.rests, one.arrives, one.frames) == (9.0, 13.5, 450)
    assert np.all(np.diff(one.along) >= 0)
    assert np.ptp(one.along[:46]) < 1
    assert one.along[0] == pytest.approx(0.5 * COURSE.length)
    assert one.along[270:] == pytest.approx(0.9 * COURSE.length)


def test_from_its_rest_on_nothing_moves():
    one = ride()
    assert len({one.poses[number] for number in range(270, 420)}) == 1
    assert len({one.poses[number] for number in range(46)}) == 1


@pytest.mark.parametrize("frames", [255, 419, 420])
def test_a_map_has_the_frames_the_beat_asks_for(frames):
    # A clip moved onto a beat gets half a frame more than it has.
    for seconds in (frames / 30, (frames + 0.5) / 30):
        assert ride(seconds=seconds).frames == frames


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("style", [PLAINS, HILLS])
@pytest.mark.parametrize("tilted", [True, False])
@pytest.mark.parametrize("km", [3, 40, 250])
def test_all_of_the_way_is_on_the_frame_in_the_end(size, style, tilted, km):
    one = ride(on=course(km), size=size, style=style, tilted=tilted)
    at = seen(one, -1, np.linspace(0, one.course.length, 500))
    low, high = at.min(axis=0), at.max(axis=0)

    edge = 96 / np.array(size)
    assert np.all(low > edge - 0.01) and np.all(high < 1 - edge + 0.01)
    # As large as it can be, but for a way so short that the ground would blur.
    if km > 3:
        assert ((high - low) / (1 - 2 * edge)).max() > 0.97


@pytest.mark.parametrize("size", SIZES)
def test_a_short_way_is_as_large_as_the_ground_stays_sharp_for(size):
    """A circuit of less than a kilometre fills its part of the frame like any other way; one so small that
    the ground would blur stands in the closest look there is."""
    circuit, yard = course(0.8), course(0.2)
    room = 1 - 2 * 96 / np.array(size)

    def fills(one):
        at = seen(one, -1, np.linspace(0, one.course.length, 500))
        return (np.ptp(at, axis=0) / room).max()

    assert fills(ride(on=circuit, size=size)) < 0.6
    near = ride(on=circuit, size=size, closest=(150.0,))
    assert fills(near) > 0.97
    assert near.narrowest > 150
    for frame in range(near.frames):
        at = seen(near, frame, np.linspace(0, circuit.length, 200))
        assert (at > 0).all()
        assert (at < 1).all()
    assert ride(on=yard, size=size, closest=(600.0,)).narrowest == pytest.approx(600)


@pytest.mark.parametrize("size", SIZES)
def test_a_camera_that_stands_still_moves_in_no_frame(size):
    one = ride(0.3, 0.7, size=size)

    assert not one.follows
    assert len(set(one.poses)) == 1
    for number in range(0, one.frames, 10):
        at = seen(one, number, [one.along[number]])
        assert np.all(at > 0.04) and np.all(at < 0.96)


WORDS = (430.0, 560.0)


def beside(size):
    """Room for words of this size in each corner."""

    def room(corner):
        unit = min(size) / 1080
        wide, high = (each * unit for each in WORDS)
        left = size[0] - 96 * unit - wide if corner[0] else 96 * unit
        top = 64 * unit if corner[1] else size[1] - 80 * unit - high
        return Box(left, top, left + wide, top + high)

    return room


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("tilted", [True, False])
@pytest.mark.parametrize("on", [COURSE, course(12), loop(), across()])
def test_the_way_keeps_off_the_words_and_fills_what_they_leave(size, tilted, on):
    room = beside(size)
    one = ride(0.0, 1.0, on=on, size=size, tilted=tilted, room_for=room)
    at = seen(one, -1, np.linspace(0, on.length, 4000)) * size
    words = room(one.corner)

    outside = np.maximum(at - words[2:], np.array(words[:2]) - at).max(axis=1)
    assert outside.min() > 20 * min(size) / 1080
    # Without the words it would hardly be larger than twice this.
    alone = ride(0.0, 1.0, on=on, size=size, tilted=tilted)
    assert one.poses[0].distance < 2.2 * alone.poses[0].distance


def test_a_long_route_keeps_its_bearing_even_across_the_short_axis():
    for on, size in ((across(), (1080, 1920)), (course(40), (1920, 1080))):
        one = ride(0.0, 1.0, on=on, size=size)
        at = seen(one, -1, np.linspace(0, on.length, 500)) * size
        wide, high = np.ptp(at, axis=0)
        assert (high > wide) == (size[1] < size[0])
        assert one.poses[-1].heading == 0


def followed(on=None, size=(1920, 1080), **more):
    return ride(0.0, 1.0, on=on or course(40), size=size, follows=True, **more)


def turns_back(values, least):
    """How often something goes the other way by less than a viewer takes for a move."""
    back, since, going = 0, values[0], 0.0
    for one, two in pairwise(values):
        step = two - one
        if step * going < 0:
            back += abs(one - since) < least
            since = one
        if step:
            going = step
    return back


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("style", [PLAINS, HILLS])
@pytest.mark.parametrize("tilted", [True, False])
def test_a_camera_that_follows_goes_one_calm_way_whatever_the_way_and_the_ground_do(
    size, style, tilted
):
    def bumps(x, y):
        return 60 * np.sin(np.atleast_1d(x) / 300) * np.cos(np.atleast_1d(y) / 200)

    one = followed(shaky(), size=size, style=style, tilted=tilted, height_at=bumps)
    assert one.follows
    poses = one.poses
    wide = np.array([pose.distance * size[0] / pose.focal for pose in poses])
    x, y, z = (np.array([getattr(pose, axis) for pose in poses]) for axis in "xyz")
    heading = np.array([pose.heading for pose in poses])

    # It turns one way, and only ever goes further off.
    assert np.all(np.diff(wide) >= -1e-6)
    assert np.all(np.diff(heading) >= -1e-9) or np.all(np.diff(heading) <= 1e-9)
    assert np.abs(np.diff(heading)).max() * 30 < 60
    for values in (x, y, z):
        assert turns_back(values, 0.05 * wide.min()) == 0
    # Hardly another speed from one frame to the next, and the marker never dashes over the frame.
    steps = np.hypot(np.diff(x), np.diff(y)) / wide[1:]
    assert np.abs(np.diff(steps)).max() < 0.003
    at = np.array([seen(one, number, [one.along[number]])[0] for number in range(one.frames)])
    assert np.hypot(*np.diff(at, axis=0).T).max() * 30 < 0.5


@pytest.mark.parametrize("size", SIZES)
def test_it_follows_from_close_by_and_then_shows_the_whole_way(size):
    one, still = followed(size=size), ride(0.0, 1.0, on=course(40), size=size)
    assert one.follows
    low, high = one.poses[60], one.poses[-1]

    assert low.distance < 0.5 * high.distance
    assert low.pitch <= high.pitch
    assert high.distance < 1.35 * still.poses[-1].distance
    # The marker comes in where the way ends, and all of that has been behind it.
    assert one.along[0] > 0 and one.along[-1] == pytest.approx(one.course.length)
    # What stands still in the end does so as long as ever.
    assert len(set(one.poses[270:])) == 1
    for number in range(0, one.frames, 5):
        at = seen(one, number, [one.along[number]])
        assert np.all(at > 0.05) and np.all(at < 0.95), number


@pytest.mark.parametrize("km", [0.5, 2])
def test_a_way_too_short_to_go_closer_to_is_seen_whole(km):
    one = followed(course(km))

    assert not one.follows
    assert len(set(one.poses)) == 1


def test_north_is_up_at_rest_for_every_seed():
    assert {ride(seed=seed).poses[-1].heading for seed in range(8)} == {0}


@pytest.mark.parametrize("bearing", [0, 90, -90, 180])
@pytest.mark.parametrize("tilted", [False, True])
def test_follow_faces_the_travel_direction_then_turns_back_to_north(bearing, tilted):
    distance = np.linspace(0, 40_000, 1000)
    angle = np.radians(bearing)
    on = drawn(distance * np.sin(angle), distance * np.cos(angle))
    one = followed(on, tilted=tilted)
    assert one.follows
    degrees = np.array([pose.heading for pose in one.poses])
    assert abs(degrees[45]) == pytest.approx(abs(bearing), abs=0.01)
    assert np.abs(np.diff(degrees)).max() * one.fps < 60
    assert np.allclose(degrees[round(one.rests * one.fps) :], 0, atol=1e-6)
    assert seen(one, 45, [one.along[45] + 300])[0, 1] < seen(one, 45, [one.along[45]])[0, 1]


def test_a_slope_before_the_camera_sends_it_over():
    low = ride(0.45, 0.5, style=HILLS)
    middle = low.poses[0]

    def wall(x, y):
        away = np.hypot(np.atleast_1d(x) - middle.x, np.atleast_1d(y) - middle.y)
        return 4000.0 * (away > 1500)

    high = ride(0.45, 0.5, style=HILLS, height_at=wall)
    assert max(pose.z for pose in high.poses) > max(pose.z for pose in low.poses)
    assert all(high._blocked(pose) < 200 for pose in high.poses[::30])


# --- what the camera shows --------------------------------------------------------------------


POSE = Pose(0.0, 0.0, 0.0, 12_000, 43, 8, 1650, 960, 540, 1920, 1080)
# The style of a country with high and low in it.
HILLS = style_for(Tone(0.0, 2_000.0), BLUE)
GRID = Grid(-20_000, -20_000, 40, 1000, 1000)


def _terrain(heights):
    down, across = np.mgrid[0:1000, 0:1000]
    checks = ((down // 25 + across // 25) % 2 * 120 + 60).astype(np.uint8)
    return Terrain(GRID, heights.astype(np.float32), np.dstack([checks] * 3), PLAINS)


def test_a_place_on_the_ground_is_drawn_where_the_lens_says_it_is():
    heights = np.zeros((1000, 1000))
    terrain = _terrain(heights)
    # One white cell of a kilometre, on dark ground.
    picture = np.full((1000, 1000, 3), 30, np.uint8)
    picture[490:515, 490:515] = 255
    terrain = Terrain(GRID, terrain.heights, picture, PLAINS)
    pose = replace(POSE, x=0.0, y=0.0, z=0.0, distance=12_000)
    middle = np.array([(490 + 515) / 2 * 40 - 20_000])
    for view in (Tilted(terrain, pose), Above(terrain, pose)):
        at, _ = view.place(middle, middle, np.zeros(1))
        bright = view.ground().astype(int).sum(axis=2) > 600
        down, across = np.nonzero(bright)
        assert (across.mean(), down.mean()) == pytest.approx(at[0], abs=12)


def test_a_hill_hides_what_lies_behind_it():
    heights = np.zeros((1000, 1000))
    heights[560:570] = 3000
    pose = replace(POSE, x=0.0, y=0.0, z=0.0, distance=8_000, pitch=30, heading=0)
    view = Tilted(_terrain(heights), pose)

    behind, before = np.array([0.0]), np.array([4_500.0])
    assert view.clear(np.zeros(1), behind, np.zeros(1))[0] < 0
    assert view.clear(np.zeros(1), before, np.zeros(1))[0] > 0


def test_the_sky_has_no_ground_and_the_ground_no_hole():
    pose = replace(POSE, x=0.0, y=0.0, z=0.0, pitch=12)
    frame = Tilted(_terrain(np.zeros((1000, 1000))), pose).ground()

    assert np.abs(frame[0].astype(int) - PLAINS.land.sky).max() < 60
    assert frame.min() > 20


def test_follow_does_not_watch_the_rider_come_toward_the_camera():
    on = drawn([0, 40000, 40000, 35000], [0, 0, 3000, 3000])
    one = followed(on)
    assert not one.follows
    assert {pose.heading for pose in one.poses} == {0}
