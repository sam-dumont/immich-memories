"""Invented routes for the route map's tests, in the middle of the South Atlantic."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from immich_memories.route_map.country import Country, MakeRide
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.terrain import PLAINS, Terrain
from immich_memories.route_map.view import Pose
from immich_memories.tracks.line import Line
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE


def winding(km: float = 12, *, start_km: float = 0, heights: bool = True) -> Line:
    """A route that swings east and west on its way north, from `start_km` along."""
    along = np.arange(start_km * 1000, (start_km + km) * 1000 + 1, 20.0)
    east = 1500 * np.sin(along / 2000)
    return Line(
        along / 1.4,
        LAT + along * 0.8 / METRES_PER_DEGREE,
        LON + east / METRES_PER_DEGREE / math.cos(math.radians(LAT)),
        500 + 250 * np.sin(along / 1700) if heights else np.full_like(along, np.nan),
    )


def course(km: float = 12) -> Course:
    line = winding(km)
    return Course.of([line], Plane.around([line]))


def drawn(east, north) -> Course:
    """A course along these metres from the middle."""
    east, north = np.asarray(east, float), np.asarray(north, float)
    along = np.append(0.0, np.cumsum(np.hypot(np.diff(east), np.diff(north))))
    line = Line(
        along / 5,
        LAT + north / METRES_PER_DEGREE,
        LON + east / METRES_PER_DEGREE / math.cos(math.radians(LAT)),
        np.full(len(along), 100.0),
    )
    return Course.of([line], Plane.around([line]))


def loop(km: float = 30) -> Course:
    """Round and back to where it started, wider than high."""
    turn, radius = np.linspace(0, 2 * math.pi, 2_000), km * 1000 / 2 / math.pi
    return drawn(1.4 * radius * np.cos(turn), 0.7 * radius * np.sin(turn))


def across(km: float = 40) -> Course:
    """From west to east, a little up and down."""
    east = np.linspace(0, km * 1000, 2_000)
    return drawn(east, 1_200 * np.sin(east / 4_000))


def shaky(km: float = 40) -> Course:
    """To the north-east with a bend every hundred metres and a large one on the whole."""
    along = np.linspace(0, km * 1000, 8_000)
    turn = along / (km * 1000)
    east = along * (0.3 + 0.4 * turn) + 60 * np.sin(along / 90)
    return drawn(east, along * 0.8 + 60 * np.cos(along / 130))


def on_even_ground(course: Course, make: MakeRide) -> Country:
    """The ride over a flat, pale country that no host has to be asked for."""
    left, top, right, bottom = course.box
    by = max(40_000.0, right - left, bottom - top)
    box = (left - by, top - by, right + by, bottom + by)
    grid = Grid.over(box, max(box[2] - box[0], box[3] - box[1]) / 1400)
    flat = np.zeros((grid.rows, grid.columns), np.float32)
    # A little lighter and darker by turns: on one even colour nobody sees the camera move.
    down, across = np.indices(flat.shape) // 4
    pale = np.array((232, 226, 208)) - 6 * ((down + across) % 2)[..., None]
    ride = make(PLAINS, lambda x, _y: np.zeros(np.shape(np.atleast_1d(x))))
    return Country(ride, Terrain(grid, flat, pale.astype(np.uint8), PLAINS), "")


_CLEAR_AIR = replace(PLAINS, far=10_000_000.0, edge=1.0)
_AROUND_IT = Grid(-4_000.0, -8_000.0, 8.0, 1_000, 1_500)
# To the north: a ridge from west to east, 120 metres wide at half its height.
_RIDGE_Y, _WIDE, _HIGH = -1_003.0, 50.0, 150.0


def a_ridge(leans: float = 0.0, bends: float = 0.0) -> Terrain:
    """A ridge that rises eastwards, white, and all behind it is black."""
    x, y = np.meshgrid(_AROUND_IT.x(), _AROUND_IT.y())
    crest = _RIDGE_Y + bends * np.sin(x / 200)
    heights = (_HIGH + leans * x) * np.exp(-(((y - crest) / _WIDE) ** 2) / 2)
    # As far down its back as nobody sees from the south.
    white = np.where(y > crest - 200, 255, 0).astype(np.uint8)
    return Terrain(
        _AROUND_IT, heights.astype(np.float32), np.repeat(white[..., None], 3, axis=2), _CLEAR_AIR
    )


def a_pose(**changes: float) -> Pose:
    pose = Pose(0.0, 0.0, 0.0, 2_000.0, 20.0, 0.0, 700.0, 240.0, 200.0, 480, 270)
    return replace(pose, **changes)
