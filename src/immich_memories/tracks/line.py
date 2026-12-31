"""The geometry every other track module works on: a recorded line, and distances along it."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

EARTH_RADIUS_M = 6_371_000.0
Floats = NDArray[np.float64]
# Epoch seconds, latitude, longitude, altitude, watts, beats of the heart a minute.
Position = tuple[float, float, float, float | None]
Point = tuple[float, float, float, float | None, float | None, float | None]
# What a person's own body did. It never leaves this machine.
OF_THE_BODY = ("powers", "hearts")
COLUMNS = ("times", "latitudes", "longitudes", "altitudes", *OF_THE_BODY)


class Zones(NamedTuple):
    """The seconds a device counted in each of somebody's own zones, the easiest first, and the
    column of the line they are zones of."""

    of: str
    seconds: tuple[float, ...]


@dataclass(frozen=True, eq=False)
class Line:
    """Positions in the order they were recorded: UTC epoch seconds, degrees, metres.

    `altitudes`, `powers` in watts and `hearts` in beats a minute hold NaN where the device wrote
    none.
    """

    # WHY: tracebacks and logs print reprs, and these say where a family was.
    times: Floats = field(repr=False)
    latitudes: Floats = field(repr=False)
    longitudes: Floats = field(repr=False)
    altitudes: Floats = field(repr=False)
    powers: Floats = field(default_factory=lambda: np.empty(0), repr=False)
    hearts: Floats = field(default_factory=lambda: np.empty(0), repr=False)
    # Of the whole line: a part of it has none.
    zones: Zones | None = field(default=None, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        for name in OF_THE_BODY:
            if not len(getattr(self, name)):
                object.__setattr__(self, name, np.full(len(self.times), np.nan))

    @classmethod
    def of(cls, points: Iterable[Position | Point]) -> Line:
        """A line of its points, sorted, one a time."""
        by_time: dict[float, tuple[float, ...]] = {}
        for point in points:
            # A position sent without body readings still occupies a whole row.
            if len(point) == 4:
                point = (*point, None, None)
            time, latitude, longitude, *sensors = point
            known = (float("nan") if value is None else value for value in sensors)
            by_time.setdefault(time, (latitude, longitude, *known))
        rows = np.array([(t, *by_time[t]) for t in sorted(by_time)], dtype=np.float64)
        rows = rows.reshape(len(by_time), len(COLUMNS))
        return cls(*(rows[:, column] for column in range(len(COLUMNS))))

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

    def on_land(self) -> Line:
        """Treat impossible land elevations as missing, with room for sensor error on either side
        of the extremes. Leave the recording and its other measurements alone."""
        invalid = (self.altitudes < -500) | (self.altitudes > 9_000)
        if not invalid.any():
            return self
        return replace(self, altitudes=np.where(invalid, np.nan, self.altitudes))

    def turned_over(self) -> Line:
        """The same way with every hill a valley."""
        return replace(self, altitudes=-self.altitudes)

    def metres_from(self, latitude: float, longitude: float) -> Floats:
        """How far every point is from one place."""
        return metres_between(self.latitudes, self.longitudes, latitude, longitude)

    def part(self, keep: slice | NDArray[np.bool_] | NDArray[np.intp]) -> Line:
        kept = Line(*(getattr(self, name)[keep] for name in COLUMNS))
        return replace(kept, zones=self.zones) if len(kept) == len(self) else kept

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
        if len(kept) == 1:
            return kept[0]
        return cls(*(np.concatenate([getattr(line, name) for line in kept]) for name in COLUMNS))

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
