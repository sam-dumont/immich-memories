"""The country a ride is drawn on, from open map data, and the plain paper it is drawn on without."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

import cv2
import numpy as np

from immich_memories.processing.memory_budget import MemoryBudget, memory_budget
from immich_memories.route_map.close_up import blocks_for
from immich_memories.route_map.course import Course
from immich_memories.route_map.failures import GROUND_FAILED, failed_lately, remember_failure
from immich_memories.route_map.journey import HeightAt, Ride
from immich_memories.route_map.pace import CLOSEST_M
from immich_memories.route_map.plane import FINE_CELL_M, Box, Floats32, Grid, Plane
from immich_memories.route_map.roads import CREDIT as ROADS_CREDIT
from immich_memories.route_map.sources import (
    CREDIT,
    GroundStore,
    HostFailed,
    NoGround,
    coarse_heights,
    picture_metres,
    surface_of,
)
from immich_memories.route_map.terrain import (
    Printed,
    Style,
    Surface,
    Terrain,
    Tone,
    sampled,
    style_for,
)
from immich_memories.route_map.town import Town
from immich_memories.route_map.view import EDGE_SHARE, Spots, visible_ground
from immich_memories.titles.map_look import Look
from immich_memories.titles.map_tiles import PICTURE_CREDIT
from immich_memories.tracks.line import Floats

__all__ = [
    "Country",
    "MakeRide",
    "closest_look",
    "ground_for_all",
    "mapped_country",
    "on_plain_paper",
]

logger = logging.getLogger(__name__)

# How far around the way the ground goes: from so far that all of a long way is seen, as far
# again. Rough heights over it are so far apart, or as many as this from side to side.
_AROUND_M, _ROUGH_CELL_M, _ROUGH_CELLS = 40_000.0, 200.0, 1_200
# Metres a cell covers, and the most cells one map holds. Each takes this many bytes at most,
# and all of them may have a quarter of the machine's memory; without knowing that, a small part.
_COARSEST_CELL_M, _STREETS_CELL_M = 13.0, 8.0
_MOST_CELLS, _UNKNOWN_CELLS = 16_000_000, 4_000_000
_BYTES_A_CELL, _SHARE_OF_MEMORY = 45, 4
# The ground close to a camera is drawn in as many cells more, for each of the map's: they are
# painted a few blocks at a time and take a tenth of the memory.
_CLOSE_CELLS = 1.5
_LOOKED_AT = 10
# What a camera comes close to is looked at more often: these many seconds apart.
_PASSES_S = 0.2
# Between two of the looks the camera sees a little more than on either.
_MORE_M = 500.0

_NONE = "The film draws its route maps on plain paper: %s"

# Makes the ride once the shape of the country is known.
MakeRide = Callable[[Style, HeightAt], Ride]


class Country:
    """A ride, the ground under it, and whom to credit for that."""

    def __init__(self, ride: Ride, terrain: Terrain, credit: str) -> None:
        self.ride, self.terrain, self.credit = ride, terrain, credit

    def under(self, make: MakeRide) -> Country | None:
        """The same ground under another ride, None when its camera sees another part of it."""
        ride = make(self.terrain.style, self.terrain.height_at)
        same = set(ride.poses) == set(self.ride.poses)
        return Country(ride, self.terrain, self.credit) if same else None


def ground_for_all(
    maps: Iterable[tuple[Plane, Course, MakeRide]], folder: Path, look: Look
) -> bool:
    """Get the ground of all of a film's maps into the cache before the first is drawn, and say
    whether it is all there: without it all of them are drawn on paper. They share one wait."""
    failed = folder / GROUND_FAILED
    if failed_lately(failed):
        logger.warning(_NONE, "a host failed less than an hour ago")
        return False
    try:
        with GroundStore(folder) as store:
            for plane, course, make in maps:
                _looked_up(store, plane, course, make, look)
    except NoGround as error:
        if isinstance(error, HostFailed):
            remember_failure(failed)
        logger.warning(_NONE, error)
        return False
    except Exception as error:  # noqa: BLE001 -- WHY: as in `mapped_country`
        logger.warning(_NONE, type(error).__name__)
        return False
    logger.info("The ground of the route maps: %.1f MB fetched", store.fetched_bytes / 1e6)
    return True


def _looked_up(
    store: GroundStore, plane: Plane, course: Course, make: MakeRide, look: Look
) -> tuple[Grid, Surface, Style, Tone]:
    """What the hosts say of the ground a ride's cameras see."""
    rough = _roughly_around(course)
    heights = coarse_heights(store, plane, rough)
    tone = Tone.of(_along(rough, heights, course))
    style = style_for(tone, look)
    tall = heights * np.float32(style.taller)
    ride = make(style, _heights_in(rough, tall))
    seen = [
        visible_ground(tall, rough, style, pose, tilted=ride.moment.tilted)
        for pose in ride.poses[:: max(1, ride.frames // _LOOKED_AT)]
    ]
    # Closer than usual the cells are finer, so that a frame shows as many of them.
    finest = FINE_CELL_M * min(1.0, round(ride.narrowest / CLOSEST_M, 6))
    grid = _grid_of(seen, course, rough, style.edge, finest)
    blocks = None
    if ride.moment.tilted:
        poses = dict.fromkeys(ride.poses[:: max(1, round(_PASSES_S * ride.fps))])
        near = [visible_ground(tall, rough, style, pose, tilted=True) for pose in poses]
        most = int(_most_cells(memory_budget()) * _CLOSE_CELLS)
        passed = [(spots.x, spots.y, spots.covers) for spots in near]
        blocks = blocks_for(grid, passed, picture_metres(plane), most)
    return grid, surface_of(store, plane, grid, seen, blocks), style, tone


def mapped_country(
    plane: Plane,
    course: Course,
    make: MakeRide,
    folder: Path,
    look: Look,
    town: Callable[[], Town] | None = None,
) -> Country | None:
    """The real country, or None when it can't be had in time. It never says why with a place."""
    try:
        with GroundStore(folder) as store:
            grid, surface, style, tone = _looked_up(store, plane, course, make, look)
        logger.info("The ground of a route map: %.1f MB fetched", store.fetched_bytes / 1e6)
    except NoGround as error:
        logger.warning("The ground of a route map can't be had: %s", error)
        return None
    except Exception as error:  # noqa: BLE001 -- WHY: other people's servers and files. No
        # detail either: an address there names the area.
        logger.warning("The ground of a route map can't be had: %s", type(error).__name__)
        return None
    credit = [CREDIT]
    if surface.fine is not None:
        credit.append(PICTURE_CREDIT)
    streets: Printed | None = None
    # Streets are only told apart from close by.
    if town is not None and grid.cell <= _STREETS_CELL_M and (found := town()):
        credit.append(ROADS_CREDIT)
        streets = partial(found.print_on, plane=plane, look=look)
    terrain = Terrain.painted(grid, surface, style, tone, streets)
    # The camera stands on the fine heights now, which can differ from the rough ones.
    return Country(make(style, terrain.height_at), terrain, " · ".join(credit))


def on_plain_paper(course: Course, make: MakeRide, look: Look) -> Country:
    """The look's own paper, flat and empty, for a ride whose ground nobody may be asked for or
    nobody has. It asks nothing and credits nobody."""
    grid = _roughly_around(course)
    flat = np.zeros((grid.rows, grid.columns), np.float32)
    style = style_for(Tone(0.0, 0.0), look)
    paper = np.empty((*flat.shape, 3), np.uint8)
    paper[:] = look.paper
    terrain = Terrain(grid, flat, paper, style)
    return Country(make(style, terrain.height_at), terrain, "")


def _roughly_around(course: Course) -> Grid:
    box = _around(course.box)
    return Grid.over(box, max(_ROUGH_CELL_M, _longer(box) / _ROUGH_CELLS))


def _longer(box: Box) -> float:
    return max(box[2] - box[0], box[3] - box[1])


def _around(box: Box) -> Box:
    by = max(_AROUND_M, _longer(box))
    return (box[0] - by, box[1] - by, box[2] + by, box[3] + by)


def _heights_in(grid: Grid, heights: Floats32) -> HeightAt:
    def height_at(x: Floats, y: Floats) -> Floats:
        across = (np.atleast_1d(x) - grid.x0) / grid.cell - 0.5
        down = (np.atleast_1d(y) - grid.y0) / grid.cell - 0.5
        return np.asarray(sampled(heights, across, down), float)

    return height_at


def _along(grid: Grid, heights: Floats32, course: Course) -> Floats32:
    """The heights within a few kilometres of the way."""
    column = ((course.x - grid.x0) / grid.cell).astype(int)
    row = ((course.y - grid.y0) / grid.cell).astype(int)
    near = np.zeros(heights.shape, np.uint8)
    near[row, column] = 1
    reach = 2 * round(4_000 / grid.cell) + 1
    return heights[cv2.dilate(near, np.ones((reach, reach), np.uint8)) > 0]


def closest_look(plane: Plane) -> float:
    """The least metres a frame's width may cover here: the ground is then as sharp as in any map,
    each of its cells a pixel of the finest picture there is."""
    return CLOSEST_M * picture_metres(plane) / FINE_CELL_M


def _grid_of(seen: list[Spots], course: Course, rough: Grid, fades: float, finest: float) -> Grid:
    """The cells that cover what the cameras see, and the way, with the edge where the ground
    fades out of sight."""
    x = np.concatenate([course.x, *(spots.x for spots in seen)])
    y = np.concatenate([course.y, *(spots.y for spots in seen)])
    # What fades is a share of the ground with its margins; of the ground inside them, a bit more.
    inside = min(float(np.ptp(x)), float(np.ptp(y))) + 2 * _MORE_M
    edge = _MORE_M + min(fades, inside * EDGE_SHARE / (1 - 2 * EDGE_SHARE))
    box = (
        max(float(x.min()) - edge, rough.x0),
        max(float(y.min()) - edge, rough.y0),
        min(float(x.max()) + edge, rough.x0 + rough.columns * rough.cell),
        min(float(y.max()) + edge, rough.y0 + rough.rows * rough.cell),
    )
    metres = (box[2] - box[0]) * (box[3] - box[1])
    # As fine as most of what the cameras see needs, and no finer.
    needs = float(np.median(np.concatenate([spots.covers for spots in seen]))) * 0.6
    cell = min(max(needs, finest), _COARSEST_CELL_M)
    return Grid.over(box, max(cell, math.sqrt(metres / _most_cells(memory_budget()))))


def _most_cells(memory: MemoryBudget | None) -> int:
    if memory is None:
        return _UNKNOWN_CELLS
    return min(_MOST_CELLS, memory.size // _SHARE_OF_MEMORY // _BYTES_A_CELL)
