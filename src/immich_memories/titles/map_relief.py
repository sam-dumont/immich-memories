"""The hills and waters under a map seen from straight above, from open map data. Without it the map
is the satellite picture on paper, only flatter."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Self

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.failures import GROUND_FAILED, failed_lately, remember_failure
from immich_memories.route_map.plane import Grid, Plane
from immich_memories.route_map.sources import (
    CREDIT,
    HEIGHTS_CREDIT,
    GroundStore,
    HostFailed,
    NoGround,
    heights_and_land,
)
from immich_memories.tracks.line import EARTH_RADIUS_M

from .map_look import Look

__all__ = ["Relief", "Seen", "Under"]

logger = logging.getLogger(__name__)

Shares = NDArray[np.float32]
# A view in world pixels at zoom 0: its middle and its width.
View = tuple[float, float, float]

_WORLD = 256.0
# Cells along the longer side, and the share of each side over which the hills fade out.
_CELLS, _FADES = 2600, 0.12
# The classes of the land cover: woods, snow and water; and how green the others are.
_WOODS, _SNOW, _WATER = 10, 70, 80
_GREEN = {10: 0.85, 20: 0.35, 30: 0.25, 40: 0.10, 90: 0.35, 95: 0.85, 100: 0.2}
# Hills seen from far away are drawn taller: over cells of a hundred metres a slope is gentle.
_TALLER, _TALLER_A_CELL = 1.0, 0.004
# The light that falls everywhere, and the brightest and darkest a slope may be.
_AMBIENT, _DARKEST, _BRIGHTEST = 0.62, 0.72, 1.12
# Closer than so many pixels to a cell the hills are only smears: from there on they go.
_CELL_SHOWS, _CELL_SMEARS = 3.0, 8.0
_MEASURED_M = 30.0


class Seen(NamedTuple):
    """What is known of each pixel of a frame, as shares: how much light its slope gets, water,
    snow, green, and how much any of it counts there."""

    light: Shares
    water: Shares
    snow: Shares
    green: Shares
    known: Shares
    # The same for water, which a close look still has some use for.
    known_water: Shares
    # And for woods and snow: nothing from so far up that only the hills and the sea are known.
    known_land: Shares

    def over(self, other: Seen) -> Seen:
        """This where it is known, and the other around it."""
        rest = 1 - self.known_water
        mixed = (
            mine * self.known_water + its * rest
            for mine, its in zip(self[:4], other[:4], strict=True)
        )
        known = (mine + its * rest for mine, its in zip(self[4:], other[4:], strict=True))
        return Seen(*mixed, *known)


class Under(NamedTuple):
    """What lies under a view, still as bytes: a frame asks for a few rows of it at a time."""

    layers: NDArray[np.uint8]
    sure: NDArray[np.uint8]
    # How much the hills count from this height, and whether the land cover is known.
    near: float
    has_land: bool
    around: Under | None = None

    def rows(self, some: slice) -> Seen:
        light, water, snow, green = (
            self.layers[some, :, layer].astype(np.float32) / np.float32(255) for layer in range(4)
        )
        sure = self.sure[some].astype(np.float32) / np.float32(255)
        known = sure * np.float32(self.near)
        seen = Seen(light * 2, water, snow, green, known, sure, known * self.has_land)
        return seen if self.around is None else seen.over(self.around.rows(some))


@dataclass(frozen=True, eq=False)
class Relief:
    """An area's hills and land cover, smaller and smaller, for any view over it."""

    left: float
    top: float
    cell: float
    copies: Sequence[NDArray[np.uint8]] = field(repr=False)
    known: NDArray[np.uint8] = field(repr=False)
    credit: str = CREDIT
    has_land: bool = True
    # How far apart what was measured is, which cells may be closer than.
    measured: float = 0.0

    @classmethod
    def under(cls, views: Sequence[View], tall: float, look: Look, folder: Path) -> Self | None:
        """The ground under views `tall` times as high as wide, None when nobody has it."""
        left = min(x - wide / 2 for x, _, wide in views)
        right = max(x + wide / 2 for x, _, wide in views)
        top = min(y - wide * tall / 2 for _, y, wide in views)
        bottom = max(y + wide * tall / 2 for _, y, wide in views)
        # Room for the fading, on every side.
        aside, over = (right - left) * _FADES * 1.4, (bottom - top) * _FADES * 1.4
        left, right, top, bottom = left - aside, right + aside, top - over, bottom + over
        middle = (top + bottom) / 2
        squeeze = 1 / math.cosh(math.pi * (1 - 2 * middle / _WORLD))
        plane = Plane(
            (left + right) / 2 / _WORLD, middle / _WORLD, 2 * math.pi * EARTH_RADIUS_M * squeeze
        )
        metres = plane.world / _WORLD
        box = tuple(
            (value - around) * metres
            for value, around in (
                (left, (left + right) / 2), (top, middle), (right, (left + right) / 2), (bottom, middle),
            )
        )  # fmt: skip
        cell = max(right - left, bottom - top) * metres / _CELLS
        grid = Grid.over((box[0], box[1], box[2], box[3]), cell)
        found = _ground(folder, plane, grid)
        if found is None:
            return None
        heights, land, whole = found
        layers = _layers(heights, land, cell, look)
        copies = [layers]
        while min(copies[-1].shape[:2]) > 128:
            copies.append(_half(copies[-1]))
        credit = CREDIT if whole else HEIGHTS_CREDIT
        known = _fading(layers.shape[0], layers.shape[1])
        apart = max(cell, _MEASURED_M) / metres
        return cls(left, top, cell / metres, copies, known, credit, whole, apart)

    def seen(self, view: View, size: tuple[int, int]) -> Under:
        (x, y, across), (wide, high) = view, size
        pixel = across / wide
        level = min(max(0, round(math.log2(max(pixel / self.cell, 1e-6)))), len(self.copies) - 1)
        corner = x - across / 2, y - pixel * high / 2
        four = self._warped(self.copies[level], self.cell * 2**level, corner, pixel, size)
        smaller = self._warped(self.known, self.cell * 8, corner, pixel, size)
        apart = max(self.cell, self.measured)
        close = math.log(max(apart / pixel, 1e-6) / _CELL_SHOWS)
        near = min(1.0, max(0.0, close / math.log(_CELL_SMEARS / _CELL_SHOWS)))
        return Under(four, smaller, 1 - near, self.has_land)

    def _warped(
        self,
        picture: NDArray[np.uint8],
        cell: float,
        corner: tuple[float, float],
        pixel: float,
        size: tuple[int, int],
    ) -> NDArray[np.uint8]:
        much = pixel / cell
        shift = [
            (at + pixel / 2 - start) / cell - 0.5
            for at, start in zip(corner, (self.left, self.top), strict=True)
        ]
        turn = np.array([[much, 0, shift[0]], [0, much, shift[1]]])
        flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
        return np.asarray(cv2.warpAffine(picture, turn, size, flags=flags), np.uint8)


def _ground(
    folder: Path, plane: Plane, grid: Grid
) -> tuple[NDArray[np.float32], NDArray[np.uint8], bool] | None:
    """The heights and the land cover, None when they can't be had. It never says why with a
    place: logs travel into reports."""
    failed = folder / GROUND_FAILED
    if failed_lately(failed):
        return None
    try:
        with GroundStore(folder) as store:
            found = heights_and_land(store, plane, grid)
        logger.info("The ground of a trip map: %.1f MB fetched", store.fetched_bytes / 1e6)
        return found
    except NoGround as error:
        if isinstance(error, HostFailed):
            remember_failure(failed)
        logger.warning("A trip map goes without its hills: %s", error)
    except Exception as error:  # noqa: BLE001 -- WHY: other people's servers and files
        logger.warning("A trip map goes without its hills: %s", type(error).__name__)
    return None


def _half(layers: NDArray[np.uint8]) -> NDArray[np.uint8]:
    high, wide = layers.shape[0] // 2 * 2, layers.shape[1] // 2 * 2
    half = cv2.resize(layers[:high, :wide], (wide // 2, high // 2), interpolation=cv2.INTER_AREA)
    return np.asarray(half, np.uint8)


def _fading(high: int, wide: int) -> NDArray[np.uint8]:
    """One in the middle, nothing at the edge: the hills begin without a line."""
    down, across = (np.linspace(0, 1, math.ceil(side / 8)) for side in (high, wide))
    rows, columns = (np.clip(np.minimum(at, 1 - at) / _FADES, 0, 1) for at in (down, across))
    share = np.outer(rows * rows * (3 - 2 * rows), columns * columns * (3 - 2 * columns))
    return np.asarray(np.rint(share * 255), np.uint8)


def _layers(heights: Shares, land: NDArray[np.uint8], cell: float, look: Look) -> NDArray[np.uint8]:
    taller = _TALLER * (1 + _TALLER_A_CELL * cell)
    south, east = np.gradient(cv2.GaussianBlur(heights, (0, 0), 1.6), cell / taller)
    turn, up = math.radians(look.sun[0]), math.radians(look.sun[1])
    # Towards the sun: east and north of the ground. South is down the grid.
    sun = math.sin(turn) * math.cos(up), math.cos(turn) * math.cos(up), math.sin(up)
    slope = np.sqrt(1 + south * south + east * east)
    falls = np.maximum((-east * sun[0] + south * sun[1] + sun[2]) / slope, 0) / sun[2]
    light = np.clip(_AMBIENT + (1 - _AMBIENT) * falls, _DARKEST, _BRIGHTEST)
    green = np.zeros(256, np.float32)
    for kind, share in _GREEN.items():
        green[kind] = share
    water, snow = (np.asarray(land == kind, np.float32) for kind in (_WATER, _SNOW))
    light = np.where(water > 0, 1.0, light)
    soft = [cv2.GaussianBlur(layer, (0, 0), 0.7) for layer in (water, snow, green[land])]
    layers = np.stack([light / 2, *soft], axis=2)
    return np.asarray(np.rint(np.clip(layers, 0, 1) * 255), np.uint8)
