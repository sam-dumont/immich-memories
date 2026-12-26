"""Where things sit on a route map, for a tall, a square or a wide film."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

import numpy as np

from immich_memories.route_map.course import Box
from immich_memories.route_map.scene import Look
from immich_memories.tracks.line import Floats

Spot = tuple[float, float]


@dataclass(frozen=True)
class Layout:
    """Pixels: the big card, the marker while the camera follows it, the whole route, the words.

    `chart` is where the climbs are drawn and `floor` where the map ends above them; without a
    chart the map fills the frame.
    """

    width: int
    height: int
    unit: float
    card: Spot
    card_box: tuple[float, float]
    marker: Spot
    route: Box
    words: Spot
    thumb: float
    chart: Box | None = None
    floor: int = 0

    @classmethod
    def of(cls, width: int, height: int, look: Look) -> Self:
        shape = width / height
        kind = 0 if shape < 0.85 else 1 if shape < 1.2 else 2
        with_chart = look is Look.PROFILE
        card, box, marker, route, words = _SHARES[with_chart][kind]
        chart = _CHARTS[kind] if with_chart else None
        unit = min(width, height) / 1080
        return cls(
            width,
            height,
            unit,
            _spot(card, width, height),
            _spot(box, width, height),
            _spot(marker, width, height),
            _box(route, width, height),
            _spot(words, width, height),
            (165 if kind < 2 else 150) * unit,
            _box(chart[0], width, height) if chart else None,
            round(chart[1] * height) if chart else height,
        )


def _spot(shares: Spot, width: int, height: int) -> Spot:
    return shares[0] * width, shares[1] * height


def _box(shares: Box, width: int, height: int) -> Box:
    return shares[0] * width, shares[1] * height, shares[2] * width, shares[3] * height


# Tall, square, wide: the card's middle, its box, the marker, the whole route, the words.
_SHARES: dict[bool, tuple[tuple[Spot, Spot, Spot, Box, Spot], ...]] = {
    False: (
        ((0.5, 0.30), (0.80, 0.42), (0.5, 0.66), (0.16, 0.13, 0.84, 0.70), (0.06, 0.81)),
        ((0.5, 0.32), (0.70, 0.50), (0.5, 0.71), (0.17, 0.13, 0.83, 0.72), (0.05, 0.83)),
        ((0.73, 0.46), (0.42, 0.74), (0.34, 0.56), (0.34, 0.14, 0.90, 0.86), (0.045, 0.79)),
    ),
    True: (
        ((0.5, 0.245), (0.80, 0.36), (0.5, 0.52), (0.17, 0.11, 0.83, 0.50), (0.06, 0.905)),
        ((0.5, 0.25), (0.66, 0.40), (0.5, 0.52), (0.17, 0.12, 0.83, 0.50), (0.05, 0.875)),
        ((0.75, 0.35), (0.42, 0.56), (0.34, 0.45), (0.20, 0.12, 0.80, 0.56), (0.045, 0.80)),
    ),
}
_CHARTS: tuple[tuple[Box, float], ...] = (
    ((0.06, 0.755, 0.94, 0.88), 0.62),
    ((0.05, 0.77, 0.95, 0.85), 0.62),
    ((0.28, 0.83, 0.95, 0.94), 0.68),
)


def thumbs_beside(route: Floats, places: Floats, sizes: Sequence[Spot], free: Box) -> list[Spot]:
    """A spot for every small picture: near its place, off the line, clear of the others."""
    taken: list[Box] = []
    spots = []
    for place, (width, height) in zip(places, sizes, strict=True):
        best, least = (float(place[0]), float(place[1])), math.inf
        for away in np.array([0.9, 1.15, 1.5, 2.0, 2.7, 3.5]) * max(width, height):
            for turn in np.linspace(0, 2 * math.pi, 24, endpoint=False):
                x, y = place[0] + math.cos(turn) * away, place[1] + math.sin(turn) * away
                box = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
                cost = _cost(box, route, places, taken, free) + 0.4 * away / width
                if cost < least:
                    best, least = (float(x), float(y)), cost
        spots.append(best)
        taken.append(_around(best, (width, height)))
    return spots


def _around(spot: Spot, size: Spot) -> Box:
    return (
        spot[0] - size[0] / 2,
        spot[1] - size[1] / 2,
        spot[0] + size[0] / 2,
        spot[1] + size[1] / 2,
    )


def _cost(box: Box, route: Floats, places: Floats, taken: Sequence[Box], free: Box) -> float:
    left, top, right, bottom = box
    outside = left < free[0] or top < free[1] or right > free[2] or bottom > free[3]
    covered = 40 * float(_inside(route, box).mean()) + 3 * float(_inside(places, box).sum())
    crowded = sum(
        1
        for other in taken
        if min(right, other[2]) > max(left, other[0]) - 8
        and min(bottom, other[3]) > max(top, other[1]) - 8
    )
    return 60 * outside + covered + 30 * crowded


def _inside(points: Floats, box: Box) -> np.ndarray:
    x, y = points[:, 0], points[:, 1]
    return (x > box[0] - 6) & (x < box[2] + 6) & (y > box[1] - 6) & (y < box[3] + 6)
