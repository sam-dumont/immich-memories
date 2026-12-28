"""Flat ground around a map's middle, in metres right and down from it, and a grid of cells on it."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from immich_memories.tracks.line import Floats

__all__ = ["Floats32", "Grid", "Plane"]

Floats32 = NDArray[np.float32]
_Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Plane:
    """Web Mercator, scaled so that a metre is a metre where the map is.

    `x0`, `y0` is the middle, as a share of the world's width from the top left corner.
    """

    x0: float = field(repr=False)
    y0: float = field(repr=False)
    world: float


@dataclass(frozen=True)
class Grid:
    """Square cells of `cell` metres on a plane, from the corner (`x0`, `y0`) right and down."""

    x0: float
    y0: float
    cell: float
    columns: int
    rows: int

    @classmethod
    def over(cls, box: _Box, cell: float) -> Grid:
        columns, rows = (max(2, math.ceil((box[n + 2] - box[n]) / cell)) for n in (0, 1))
        return cls(box[0], box[1], cell, columns, rows)

    def x(self) -> Floats:
        return self.x0 + (np.arange(self.columns) + 0.5) * self.cell

    def y(self) -> Floats:
        return self.y0 + (np.arange(self.rows) + 0.5) * self.cell
