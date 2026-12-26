"""The geometry every other track module works on: a recorded line, and distances along it."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

import numpy as np
from numpy.typing import NDArray

EARTH_RADIUS_M = 6_371_000.0
CLIMB_STEP_M = 10.0
Floats = NDArray[np.float64]


@dataclass(frozen=True, eq=False)
class Line:
    """Positions in the order they were recorded: UTC epoch seconds, degrees, metres.

    `altitudes` holds NaN where the device wrote none.
    """

    # WHY: tracebacks and logs print reprs, and these say where a family was.
    times: Floats = field(repr=False)
    latitudes: Floats = field(repr=False)
    longitudes: Floats = field(repr=False)
    altitudes: Floats = field(repr=False)

    @classmethod
    def of(cls, points: Iterable[tuple[float, float, float, float | None]]) -> Line:
        """A line from (epoch seconds, latitude, longitude, altitude), sorted, one point a time."""
        by_time: dict[float, tuple[float, float, float]] = {}
        for time, latitude, longitude, altitude in points:
            by_time.setdefault(
                time, (latitude, longitude, float("nan") if altitude is None else altitude)
            )
        rows = np.array([(t, *by_time[t]) for t in sorted(by_time)], dtype=np.float64)
        rows = rows.reshape(-1, 4)
        return cls(rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3])

    def __len__(self) -> int:
        return len(self.times)

    @property
    def start(self) -> float:
        return float(self.times[0])

    @property
    def end(self) -> float:
        return float(self.times[-1])

    @property
    def seconds(self) -> float:
        return self.end - self.start

    def steps(self) -> Floats:
        """Metres from each point to the next; one shorter than the line."""
        return metres_between(
            self.latitudes[:-1], self.longitudes[:-1], self.latitudes[1:], self.longitudes[1:]
        )

    def along(self) -> Floats:
        """Metres travelled at each point."""
        return np.concatenate(([0.0], np.cumsum(self.steps())))

    @property
    def metres(self) -> float:
        return float(self.steps().sum())

    @property
    def climb(self) -> float:
        """Metres gained, counted in steps of `CLIMB_STEP_M` so that sensor noise adds nothing."""
        known = self.altitudes[np.isfinite(self.altitudes)]
        if not len(known):
            return 0.0
        gained, low = 0.0, float(known[0])
        for altitude in known.tolist():
            if altitude >= low + CLIMB_STEP_M:
                gained, low = gained + altitude - low, altitude
            elif altitude <= low - CLIMB_STEP_M or (gained == 0.0 and altitude < low):
                low = altitude
        return gained

    def metres_from(self, latitude: float, longitude: float) -> Floats:
        """How far every point is from one place."""
        return metres_between(self.latitudes, self.longitudes, latitude, longitude)

    def part(self, keep: slice | NDArray[np.bool_] | NDArray[np.intp]) -> Line:
        return Line(
            self.times[keep], self.latitudes[keep], self.longitudes[keep], self.altitudes[keep]
        )

    def between(self, start: float, end: float) -> Line:
        """The points recorded from `start` to `end`, both included."""
        first = int(np.searchsorted(self.times, start, side="left"))
        last = int(np.searchsorted(self.times, end, side="right"))
        return self.part(slice(first, last))

    @classmethod
    def joined(cls, lines: Sequence[Line]) -> Line:
        """Several lines as one; what a later one says of a time already covered is dropped."""
        kept = [lines[0]]
        for line in lines[1:]:
            if len(after := line.part(line.times > kept[-1].end)):
                kept.append(after)
        names = ("times", "latitudes", "longitudes", "altitudes")
        return cls(*(np.concatenate([getattr(line, name) for line in kept]) for name in names))

    def split(self, breaks: NDArray[np.bool_]) -> list[Line]:
        """Cut after every point `breaks` marks; `breaks` is one shorter than the line."""
        edges = [0, *(np.flatnonzero(breaks) + 1).tolist(), len(self)]
        return [self.part(slice(a, b)) for a, b in zip(edges, edges[1:], strict=False) if b > a]

    def shifted(self, seconds: float) -> Line:
        """The same line told on another clock."""
        return replace(self, times=self.times + seconds)


def metres_between(
    lat1: Floats | float, lon1: Floats | float, lat2: Floats | float, lon2: Floats | float
) -> Floats:
    """Great-circle distance, element by element."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    h = (
        np.sin((p2 - p1) / 2) ** 2
        + np.cos(p1) * np.cos(p2) * np.sin(np.radians(np.subtract(lon2, lon1)) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))


def epoch(moment: datetime) -> float:
    """UTC seconds; a time without a zone is UTC, which is what the formats prescribe."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()
