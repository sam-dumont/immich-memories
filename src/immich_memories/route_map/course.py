"""A day's recorded lines on flat ground: metres right and down from the map's middle."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Self

import numpy as np

from immich_memories.route_map.plane import Box, Plane
from immich_memories.tracks.line import OF_THE_BODY, Floats, Line
from immich_memories.tracks.power import mean_of, seconds_of

_MOST_POINTS = 4000
# Two places of a course are never at the same distance: pieces sit this far apart on it.
_BETWEEN_PIECES_M = 1e-3
# Slower than this, in metres a second, is a stop.
_STANDS = 0.3
# A straight line between heights this far apart tells too little for a local gradient.
_HEIGHT_GAP_M = 100.0


@dataclass(frozen=True, eq=False)
class Course:
    """The pieces of one day, one after the other. Nothing is ever drawn between two pieces.

    `along` is the distance travelled at each point and `starts` the index each piece begins at.
    `altitudes` is None when the device wrote too few to draw, `work` and `worked` when nobody can
    say how hard it was: the joules up to each point, and the seconds on the move they took.
    """

    along: Floats
    x: Floats = field(repr=False)
    y: Floats = field(repr=False)
    altitudes: Floats | None = field(repr=False)
    starts: tuple[int, ...]
    times: Floats = field(repr=False)
    # By the column of the line: what a sensor came to up to each point, and over how many seconds.
    sensed: dict[str, tuple[Floats, Floats]] = field(default_factory=dict, repr=False)
    # What the profile bridges only for drawing.
    height_gaps: tuple[tuple[float, float], ...] = field(default=(), repr=False)

    @classmethod
    def of(cls, lines: Sequence[Line], plane: Plane) -> Self:
        step = max(5.0, sum(line.metres for line in lines) / _MOST_POINTS)
        lines = [line.on_land() for line in lines]
        known = [float(np.isfinite(line.altitudes).mean()) for line in lines]
        whole = Line.joined(lines)
        sensors = [name for name in OF_THE_BODY if mean_of(whole, name) is not None]
        rows: list[tuple[Floats, ...]] = []
        starts: list[int] = []
        gaps: list[tuple[float, float]] = []
        base = 0.0
        done = np.zeros((len(sensors), 2))
        for line in lines:
            travelled = line.along()
            at = np.linspace(0.0, travelled[-1], max(2, math.ceil(travelled[-1] / step) + 1))
            x, y = plane.metres(line.latitudes, line.longitudes)
            high = np.isfinite(line.altitudes)
            known_at = travelled[high]
            for i in np.flatnonzero(np.diff(known_at) > _HEIGHT_GAP_M):
                gaps.append((base + known_at[i], base + known_at[i + 1]))
            heights = (
                np.interp(at, known_at, line.altitudes[high]) if high.any() else np.zeros_like(at)
            )
            sensed = [
                before[:, None] + _sensed(line, name)
                for before, name in zip(done, sensors, strict=True)
            ]
            done = np.array([each[:, -1] for each in sensed]).reshape(-1, 2)
            starts.append(sum(len(row[0]) for row in rows))
            rows.append(
                (
                    base + at,
                    np.interp(at, travelled, x),
                    np.interp(at, travelled, y),
                    heights,
                    np.interp(at, travelled, line.times),
                    *(np.interp(at, travelled, row) for each in sensed for row in each),
                )
            )
            base += float(travelled[-1]) + _BETWEEN_PIECES_M
        columns = (np.concatenate(column) for column in zip(*rows, strict=True))
        along, x, y, heights, times, *others = columns
        shown = heights if min(known) > 0.9 else None
        pairs = zip(others[::2], others[1::2], strict=True)
        return cls(
            along,
            x,
            y,
            shown,
            tuple(starts),
            times,
            dict(zip(sensors, pairs, strict=True)),
            tuple(gaps),
        )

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

    def slope(self, since: float, until: float) -> float:
        """Metres up for a metre of way between two places; not a number without heights."""
        if self.altitudes is None:
            return math.nan
        low, high = np.interp([since, until], self.along, self.altitudes)
        return float(high - low) / max(until - since, 1.0)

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

    def seconds(self, since: float, until: float) -> float:
        """The time between two places on the way, the stops left out."""
        speed = self.speed(since, until)
        return (until - since) / speed if speed else 0.0

    def speed(self, since: float, until: float) -> float:
        """The metres a second between two places on the way, the stops left out."""
        inside = (self.along > since) & (self.along < until)
        along = np.concatenate(([since], self.along[inside], [until]))
        steps, took = np.diff(along), np.diff(np.interp(along, self.along, self.times))
        goes = (took > 0) & (steps > 0)
        goes &= steps > _STANDS * np.where(took > 0, took, 1.0)
        return float(steps[goes].sum() / took[goes].sum()) if goes.any() else 0.0

    def mean(self, sensor: str, since: float, until: float) -> float:
        """What a sensor said between two places on the way, the stops left out; NaN where it said
        nothing."""
        if sensor not in self.sensed:
            return math.nan
        came_to, seconds = (
            float(np.diff(np.interp((since, until), self.along, each))[0])
            for each in self.sensed[sensor]
        )
        return came_to / seconds if seconds > 0 else math.nan

    def at(self, along: Floats | float) -> tuple[Floats, Floats]:
        x, y = np.interp(along, self.along, self.x), np.interp(along, self.along, self.y)
        return np.asarray(x), np.asarray(y)


def _sensed(line: Line, name: str) -> Floats:
    """What a sensor came to and the seconds, up to each point, of the steps on the move where it
    said something."""
    values, seconds = getattr(line, name)[:-1], seconds_of(line)[:-1]
    counts = np.isfinite(values) & (line.steps() > _STANDS * np.diff(line.times))
    seconds = np.where(counts, seconds, 0.0)
    came_to = np.where(counts, values, 0.0) * seconds
    return np.array([np.append(0.0, np.cumsum(each)) for each in (came_to, seconds)])
