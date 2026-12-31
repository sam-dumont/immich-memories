"""Flat ground around a map's middle, in metres right and down from it, and a grid of cells on it."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from immich_memories.tracks.line import EARTH_RADIUS_M, Floats, Line

__all__ = ["FINE_CELL_M", "Box", "Floats32", "Grid", "Plane", "finer_than_usual"]

# The finest cells of a map that shows a few kilometres across or more, in metres.
FINE_CELL_M = 3.0

Floats32 = NDArray[np.float32]
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Plane:
    """Web Mercator, scaled so that a metre is a metre where the map is.

    `x0`, `y0` is the middle, as a share of the world's width from the top left corner.
    """

    x0: float = field(repr=False)
    y0: float = field(repr=False)
    world: float

    @classmethod
    def around(cls, lines: Iterable[Line]) -> Plane:
        lines = list(lines)
        latitudes = np.concatenate([line.latitudes for line in lines])
        longitudes = np.concatenate([line.longitudes for line in lines])
        x, y = _shares(latitudes, longitudes)
        middle = math.radians(float(latitudes.min() + latitudes.max()) / 2)
        return cls(
            float(x.min() + x.max()) / 2,
            float(y.min() + y.max()) / 2,
            2 * math.pi * EARTH_RADIUS_M * math.cos(middle),
        )

    def metres(self, latitudes: Floats, longitudes: Floats) -> tuple[Floats, Floats]:
        x, y = _shares(latitudes, longitudes)
        return (x - self.x0) * self.world, (y - self.y0) * self.world


def _shares(latitudes: Floats, longitudes: Floats) -> tuple[Floats, Floats]:
    lat = np.radians(np.clip(latitudes, -85.0, 85.0))
    down = (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / math.pi) / 2
    return (np.asarray(longitudes) + 180) / 360, down


def finer_than_usual(cell: float) -> float:
    """How many times finer these cells are than `FINE_CELL_M`: 1 for all that aren't."""
    return max(1.0, FINE_CELL_M / cell)


@dataclass(frozen=True)
class Grid:
    """Square cells of `cell` metres on a plane, from the corner (`x0`, `y0`) right and down."""

    x0: float
    y0: float
    cell: float
    columns: int
    rows: int

    @classmethod
    def over(cls, box: Box, cell: float) -> Grid:
        columns, rows = (max(2, math.ceil((box[n + 2] - box[n]) / cell)) for n in (0, 1))
        return cls(box[0], box[1], cell, columns, rows)

    def x(self) -> Floats:
        return self.x0 + (np.arange(self.columns) + 0.5) * self.cell

    def y(self) -> Floats:
        return self.y0 + (np.arange(self.rows) + 0.5) * self.cell
