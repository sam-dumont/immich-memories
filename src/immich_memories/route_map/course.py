"""A day's recorded lines on flat ground: metres right and down from the map's middle."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Self

import numpy as np

from immich_memories.route_map.clock import clock_of
from immich_memories.tracks.line import EARTH_RADIUS_M, Floats, Line

_MOST_POINTS = 4000
# Two places of a course are never at the same distance: pieces sit this far apart on it.
_BETWEEN_PIECES_M = 1e-3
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
    def around(cls, lines: Iterable[Line]) -> Self:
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


@dataclass(frozen=True, eq=False)
class Course:
    """The pieces of one day, one after the other. Nothing is ever drawn between two pieces.

    `along` is the distance travelled at each point and `starts` the index each piece begins at.
    `altitudes` is None when the device wrote too few to draw.
    """

    along: Floats
    x: Floats = field(repr=False)
    y: Floats = field(repr=False)
    altitudes: Floats | None = field(repr=False)
    starts: tuple[int, ...]
    times: Floats = field(repr=False)
    # The seconds that count up to each point (`clock_of`), without those between two pieces.
    clock: Floats = field(repr=False)

    @classmethod
    def of(cls, lines: Sequence[Line], plane: Plane) -> Self:
        step = max(5.0, sum(line.metres for line in lines) / _MOST_POINTS)
        known = [float(np.isfinite(line.altitudes).mean()) for line in lines]
        rows: list[tuple[Floats, ...]] = []
        starts: list[int] = []
        base = counted = 0.0
        for line in lines:
            travelled = line.along()
            at = np.linspace(0.0, travelled[-1], max(2, math.ceil(travelled[-1] / step) + 1))
            x, y = plane.metres(line.latitudes, line.longitudes)
            high = np.isfinite(line.altitudes)
            heights = (
                np.interp(at, travelled[high], line.altitudes[high])
                if high.any()
                else np.zeros_like(at)
            )
            clock = clock_of(line)
            starts.append(sum(len(row[0]) for row in rows))
            rows.append(
                (
                    base + at,
                    np.interp(at, travelled, x),
                    np.interp(at, travelled, y),
                    heights,
                    np.interp(at, travelled, line.times),
                    counted + np.interp(at, travelled, clock),
                )
            )
            base += float(travelled[-1]) + _BETWEEN_PIECES_M
            counted += float(clock[-1])
        columns = (np.concatenate(column) for column in zip(*rows, strict=True))
        along, x, y, heights, times, clock = columns
        shown = heights if min(known) > 0.9 else None
        return cls(along, x, y, shown, tuple(starts), times, clock)

    @property
    def length(self) -> float:
        return float(self.along[-1])

    @property
    def box(self) -> Box:
        return (
            float(self.x.min()),
            float(self.y.min()),
            float(self.x.max()),
            float(self.y.max()),
        )

    @property
    def joins(self) -> tuple[float, ...]:
        """Where one piece stops and the next begins somewhere else."""
        return tuple(float(self.along[start]) for start in self.starts[1:])

    def metres_at(self, moment: float) -> float:
        """How far along the course a moment is; between two pieces, the end of the first."""
        return float(np.interp(moment, self.times, self.along))

    def legs(self, metres: Sequence[float]) -> list[float]:
        """The seconds that count up to the first of these places, between them, and to the end."""
        at = np.interp(metres, self.along, self.clock)
        return np.diff(np.concatenate(([0.0], at, self.clock[-1:]))).clip(0).tolist()

    def at(self, along: Floats | float) -> tuple[Floats, Floats]:
        x, y = np.interp(along, self.along, self.x), np.interp(along, self.along, self.y)
        return np.asarray(x), np.asarray(y)

    def altitude_at(self, along: Floats | float) -> Floats:
        heights = np.zeros_like(self.along) if self.altitudes is None else self.altitudes
        return np.asarray(np.interp(along, self.along, heights))

    def between(self, start: float, end: float) -> list[Floats]:
        """The lines from one distance to another, as rows of x and y: one for every piece."""
        lines = []
        for first, after in zip(self.starts, [*self.starts[1:], len(self.along)], strict=True):
            begins, ends = max(start, self.along[first]), min(end, self.along[after - 1])
            if ends <= begins:
                continue
            inside = self.along[first:after]
            inside = inside[(inside > begins) & (inside < ends)]
            lines.append(np.stack(self.at(np.concatenate(([begins], inside, [ends]))), axis=1))
        return lines

    def smoothed_altitudes(self) -> Self:
        """Altitudes without the sensor's steps, for a profile or a contour."""
        if self.altitudes is None:
            return self
        kernel = np.hanning(min(len(self.altitudes) // 8, 40) * 2 + 3)
        padded = np.pad(self.altitudes, len(kernel) // 2, mode="edge")
        return replace(self, altitudes=np.convolve(padded, kernel / kernel.sum(), mode="valid"))


def box_around(courses: Iterable[Course]) -> Box:
    boxes = np.array([course.box for course in courses])
    return (*boxes[:, :2].min(axis=0).tolist(), *boxes[:, 2:].max(axis=0).tolist())
