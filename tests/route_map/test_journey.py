"""Where the marker and the camera are on every frame of a map."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.journey import Moment, Ride
from immich_memories.route_map.pace import CLOSEST_M, MAP_SECONDS, SHORTEST_SECONDS
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.terrain import PLAINS, Terrain, Tone, style_for
from immich_memories.route_map.view import Above, Lens, Pose, Tilted
from immich_memories.titles.map_look import BLUE
from tests.route_map.scenes import course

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
    **more,
):
    moment = Moment(starts * on.length, ends * on.length, **({"seconds": MAP_SECONDS} | more))
    return Ride(on, moment, style, size, 30, height_at, *closest)


def seen(one, number, along):
    """Where places of the way are on a frame, as shares of its width and height."""
    x, y = one.course.at(np.atleast_1d(along))
    at, _ = Lens(one.poses[number]).place(x, y, np.zeros(len(x)))
    return at / (one.poses[0].width, one.poses[0].height)


def test_the_marker_rides_between_the_two_flights_and_never_goes_back():
    one = ride()

    # A second and a half in, three of riding, five of standing, a second and a half out.
    assert (one.rests, one.arrives, one.frames) == (4.5, 12.5, 420)
    assert np.all(np.diff(one.along) >= 0)
    assert np.ptp(one.along[:46]) < 1
    assert one.along[0] == pytest.approx(0.5 * COURSE.length)
    assert one.along[135:] == pytest.approx(0.9 * COURSE.length)


def test_from_its_rest_on_nothing_moves():
    one = ride()
    assert len({one.poses[number] for number in range(135, 420)}) == 1
    assert len({one.poses[number] for number in range(46)}) == 1


@pytest.mark.parametrize("frames", [255, 419, 420])
def test_a_map_has_the_frames_the_beat_asks_for(frames):
    # A clip moved onto a beat gets half a frame more than it has.
    for seconds in (frames / 30, (frames + 0.5) / 30):
        assert ride(seconds=seconds).frames == frames


@pytest.mark.parametrize("size", SIZES)
def test_it_starts_so_close_that_the_marker_crosses_half_a_width_a_second(size):
    one = ride(0.5, 0.9, size=size)
    first = one.poses[0]

    in_view = size[0] * first.distance / first.focal
    assert 0.4 * COURSE.length == pytest.approx(in_view * 0.5 * 3)


def test_it_never_starts_closer_than_the_ground_is_worth_nor_further_than_the_whole():
    near, all_of_it = ride(0.5, 0.52), ride(0.0, 1.0)

    first = near.poses[0]
    assert 1920 * first.distance / first.focal == pytest.approx(CLOSEST_M)
    assert all_of_it.poses[0].distance <= all_of_it.poses[-1].distance


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("style", [PLAINS, HILLS])
@pytest.mark.parametrize("tilted", [True, False])
@pytest.mark.parametrize("km", [3, 40, 250])
def test_all_of_the_way_is_on_the_frame_in_the_end(size, style, tilted, km):
    one = ride(on=course(km), size=size, style=style, tilted=tilted)
    at = seen(one, -1, np.linspace(0, one.course.length, 500))
    low, high = at.min(axis=0), at.max(axis=0)

    wide = size[0] > size[1]
    assert np.all(low > ((0.39, 0.09) if wide else (0.09, 0.17)))
    assert np.all(high < ((0.95, 0.89) if wide else (0.91, 0.79)))
    # As large as it can be, but for a way so short that the ground would blur.
    if km > 3:
        room = np.array([0.54, 0.78] if wide else [0.8, 0.6])
        assert ((high - low) / room).max() > 0.97


@pytest.mark.parametrize("size", SIZES)
def test_a_short_way_is_as_large_as_the_ground_stays_sharp_for(size):
    """A circuit of less than a kilometre fills its part of the frame like any other way; one so small that
    the ground would blur stands in the closest look there is."""
    circuit, yard = course(0.8), course(0.2)
    room = np.array([0.54, 0.78] if size[0] > size[1] else [0.8, 0.6])

    def fills(one):
        at = seen(one, -1, np.linspace(0, one.course.length, 500))
        return (np.ptp(at, axis=0) / room).max()

    assert fills(ride(on=circuit, size=size)) < 0.6
    near = ride(on=circuit, size=size, closest=(300.0,))
    assert fills(near) > 0.97
    assert near.narrowest > 300
    for frame in range(near.frames):
        at = seen(near, frame, np.linspace(0, circuit.length, 200))
        assert (at > 0).all()
        assert (at < 1).all()
    assert ride(on=yard, size=size, closest=(600.0,)).narrowest == pytest.approx(600)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("stretch", [(0.0, 1.0), (0.1, 0.3), (0.5, 0.9), (0.85, 1.0)])
def test_the_marker_is_well_inside_every_frame_and_the_place_it_left_in_the_end(size, stretch):
    one = ride(*stretch, size=size)

    for number in range(0, one.frames, 5):
        at = seen(one, number, [one.along[number]])
        assert np.all(at > 0.09) and np.all(at < 0.91), number
    left = seen(one, -1, [one.moment.starts])
    assert np.all(left > 0) and np.all(left < 1)


def test_the_camera_moves_without_a_jerk():
    one = ride(0.3, 0.6)
    distance = np.log([pose.distance for pose in one.poses])
    x = np.array([pose.x for pose in one.poses]) / np.exp(distance)

    for values, most in ((distance, 0.007), (x, 0.01)):
        assert np.abs(np.diff(values, 2)).max() < most


def test_the_seed_gives_the_angle():
    headings = {ride(seed=seed).poses[0].heading for seed in range(8)}

    assert len(headings) == 8
    assert min(headings) < 0 < max(headings)
    assert ride(seed=3).poses == ride(seed=3).poses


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
    assert not view.seen(np.zeros(1), behind, np.zeros(1))[0]
    assert view.seen(np.zeros(1), before, np.zeros(1))[0]


def test_the_sky_has_no_ground_and_the_ground_no_hole():
    pose = replace(POSE, x=0.0, y=0.0, z=0.0, pitch=12)
    frame = Tilted(_terrain(np.zeros((1000, 1000))), pose).ground()

    assert np.abs(frame[0].astype(int) - PLAINS.land.sky).max() < 60
    assert frame.min() > 20


@pytest.mark.parametrize("size", SIZES)
def test_a_map_in_between_goes_with_the_marker_and_stays_as_close(size):
    one = ride(0.3, 0.7, size=size, whole=False, seconds=SHORTEST_SECONDS)

    assert len({pose.distance for pose in one.poses}) == 1
    for number in range(0, one.frames, 10):
        across, down = seen(one, number, one.along[number])[0]
        assert 0.2 < across < 0.8 and 0.15 < down < 0.85
    # It rides for three seconds and stands still for two and a half.
    assert (one.rests, one.arrives) == (4.5, 7.0)
    assert len({one.poses[number] for number in range(135, one.frames)}) == 1


def test_a_camera_with_the_marker_does_not_jump():
    poses = ride(0.3, 0.7, whole=False, seconds=SHORTEST_SECONDS).poses
    metres = poses[0].distance / poses[0].focal
    steps = np.hypot(np.diff([p.x for p in poses]), np.diff([p.y for p in poses])) / metres

    # Pixels a frame, and how much that changes from one frame to the next.
    assert steps.max() < 0.03 * 1920
    assert np.abs(np.diff(steps)).max() < 4
