"""The arches and doorways an opening is looked for with: every one of a calm size on a photo."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import product

import numpy as np

__all__ = ["Shape", "ShapePoints", "shape_points"]

# How many directions an edge can have, and points along the top and along each side of a shape.
_WAYS, _TOP, _SIDE = 16, 24, 14


@dataclass(frozen=True, slots=True)
class Shape:
    """In shares of the photo. `rise` is the height of its round top, 0 for a straight one."""

    middle: float
    wide: float
    top: float
    rise: float
    bottom: float


@dataclass(frozen=True, slots=True)
class ShapePoints:
    """Every shape on photos of one size, by the points an edge has to be at."""

    places: np.ndarray
    shapes: tuple[Shape, ...]
    ways: int = _WAYS

    def shape(self, row: int) -> Shape:
        return self.shapes[row]

    def fits(self, edges: np.ndarray) -> np.ndarray:
        """How well each follows the edges. Its worst part decides: a door has two sides."""
        there = np.minimum(edges.ravel()[self.places], 1)
        left, right = there[:, :_SIDE].mean(1), there[:, _SIDE + _TOP :].mean(1)
        top = there[:, _SIDE : _SIDE + _TOP].mean(1)
        worst = np.minimum(np.minimum(left, right), top)
        wide = np.array([shape.wide for shape in self.shapes])
        return worst + 0.25 * (left + right + top) / 3 + 0.12 * wide


@lru_cache(maxsize=4)
def shape_points(wide: int, high: int) -> ShapePoints | None:
    """The shapes for a photo of this size; None where it is too narrow for any."""
    shapes = tuple(_shapes(wide, high))
    if not shapes:
        return None
    points = np.array([_points(shape, wide, high) for shape in shapes]).round().astype(np.int32)
    across, down = points[..., 0].clip(0, wide - 1), points[..., 1].clip(0, high - 1)
    return ShapePoints(points[..., 2] * high * wide + down * wide + across, shapes)


def _shapes(wide: int, high: int) -> Iterator[Shape]:
    tops, bottoms = np.arange(1, high * 0.5, high * 0.04), np.linspace(0.62, 1.0, 5) * high
    upright = list(product(tops, (0.0, 0.25, 0.5, 0.72), bottoms))
    for w in np.linspace(0.3, 0.92, 11) * wide:
        middles = np.arange(w / 2 + 1, wide - w / 2 - 1, max(2, wide * 0.035))
        for middle, (top, round_by, bottom) in product(middles, upright):
            tall, rise = bottom - top, round_by * w
            if tall - rise >= 0.18 * high and tall >= 0.38 * high and 0.9 < tall / w < 3.4:
                yield Shape(middle / wide, w / wide, top / high, rise / high, bottom / high)


def _points(shape: Shape, wide: int, high: int) -> np.ndarray:
    """Across, down and which way is out, up the left side, over the top and up the right one."""
    middle, half = shape.middle * wide, shape.wide * wide / 2
    top, rise, bottom = shape.top * high, shape.rise * high, shape.bottom * high
    if rise:
        turn = np.linspace(np.pi, 2 * np.pi, _TOP + 2)[1:-1]
        across, down = middle + np.cos(turn) * half, top + rise + np.sin(turn) * rise
        out = np.arctan2(np.sin(turn) / rise, np.cos(turn) / half)
    else:
        across = np.linspace(middle - half, middle + half, _TOP + 2)[1:-1]
        down, out = np.full(_TOP, top), np.full(_TOP, -np.pi / 2)
    side = top + rise + np.linspace(0, 1, _SIDE) * (bottom - top - rise) * 0.94
    ways = np.concatenate([np.full(_SIDE, np.pi), out, np.zeros(_SIDE)])
    return np.stack(
        [
            np.concatenate([np.full(_SIDE, middle - half), across, np.full(_SIDE, middle + half)]),
            np.concatenate([side, down, side]),
            np.round(ways / (2 * np.pi) * _WAYS) % _WAYS,
        ],
        axis=1,
    )
