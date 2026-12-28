"""Invented routes for the route map's tests, in the middle of the South Atlantic."""

from __future__ import annotations

import math

import numpy as np

from immich_memories.route_map.country import Country, MakeRide
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.terrain import PLAINS, Terrain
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
