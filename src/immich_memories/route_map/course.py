"""A day's recorded lines on flat ground: metres right and down from the map's middle."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Self

import numpy as np

from immich_memories.route_map.plane import Box, Plane
from immich_memories.tracks.line import Floats, Line

_MOST_POINTS = 4000
# Two places of a course are never at the same distance: pieces sit this far apart on it.
_BETWEEN_PIECES_M = 1e-3
# Slower than this, in metres a second, is a stop.
_STANDS = 0.3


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

    @classmethod
    def of(cls, lines: Sequence[Line], plane: Plane) -> Self:
        step = max(5.0, sum(line.metres for line in lines) / _MOST_POINTS)
        known = [float(np.isfinite(line.altitudes).mean()) for line in lines]
        rows: list[tuple[Floats, ...]] = []
        starts: list[int] = []
        base = 0.0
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
            starts.append(sum(len(row[0]) for row in rows))
            rows.append(
                (
                    base + at,
                    np.interp(at, travelled, x),
                    np.interp(at, travelled, y),
                    heights,
                    np.interp(at, travelled, line.times),
                )
            )
            base += float(travelled[-1]) + _BETWEEN_PIECES_M
        columns = (np.concatenate(column) for column in zip(*rows, strict=True))
        along, x, y, heights, times = columns
        shown = heights if min(known) > 0.9 else None
        return cls(along, x, y, shown, tuple(starts), times)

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

    def along_at(self, moment: float) -> float:
        """How far along somebody was at a moment of the line's own clock."""
        return float(np.interp(moment, self.times, self.along))

    def nearest(self, x: float, y: float, until: float) -> float:
        """How far along the way comes closest to a place, up to `until`."""
        gone = self.along <= until
        return float(self.along[gone][np.argmin(np.hypot(self.x[gone] - x, self.y[gone] - y))])

    def paced(self, since: float, until: float, share: Floats) -> Floats:
        """How far along somebody was after these shares of the time they moved: slow uphill, fast
        down. A stop takes no time on a map."""
        inside = (self.along > since) & (self.along < until)
        along = np.concatenate(([since], self.along[inside], [until]))
        steps, took = np.diff(along), np.diff(np.interp(along, self.along, self.times))
        known = (took > 0) & (steps > 0)
        if not known.any():
            return since + (until - since) * share
        usual = float(np.median(steps[known] / took[known]))
        moved = np.clip(took, 0.25 * steps / usual, 4 * steps / usual)
        clock = np.concatenate(([0.0], np.cumsum(moved)))
        return np.asarray(np.interp(share * clock[-1], clock, along))

    def speed(self, since: float, until: float) -> float:
        """The metres a second between two places on the way, the stops left out."""
        inside = (self.along > since) & (self.along < until)
        along = np.concatenate(([since], self.along[inside], [until]))
        steps, took = np.diff(along), np.diff(np.interp(along, self.along, self.times))
        goes = (took > 0) & (steps > 0)
        goes &= steps > _STANDS * np.where(took > 0, took, 1.0)
        return float(steps[goes].sum() / took[goes].sum()) if goes.any() else 0.0

    def at(self, along: Floats | float) -> tuple[Floats, Floats]:
        x, y = np.interp(along, self.along, self.x), np.interp(along, self.along, self.y)
        return np.asarray(x), np.asarray(y)
