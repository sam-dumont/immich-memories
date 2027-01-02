"""What a recording measured along the way, and how much each of it has to say.

One measure for all: how much a thing really changes between the start and the finish, as a share
of what is usual for it on this same outing. A flat ride at changing speeds is told by its speed,
a walk over hills by its height, whatever either of them is called.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import partial

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.tracks.climbing import climb_of
from immich_memories.tracks.line import Floats, Line

__all__ = ["HIGH", "LOW", "SAYS_NOTHING", "Measured", "Series", "measured_on"]

# Along the way: as many places as a small graph has room for, each the mean of what is around it.
_PLACES = 160
_AROUND_SHARE, _AROUND_M = 1 / 40, 100.0
# A way that goes up and down by one in ten changes as much as a speed that doubles.
_STEEP = 0.10
# What changes by less than a quarter of itself is the same all the way.
SAYS_NOTHING = 0.25
# What changes even less is a flat line, and so are heights within these metres.
_FLAT, _FLAT_M = 0.05, 10.0
# Heights are trusted when the way goes up and down this many times as far as they ever jump.
_OVER_JUMPS = 3.0
# More graphs than this nobody reads while a point moves.
_AT_ONCE = 2
# Two graphs that go up and down together as much as this are the same picture.
_SAME_SHAPE = 0.8
# The usual range of a series, without its few extremes.
LOW, HIGH = 10, 90


class Measured(StrEnum):
    """What can be followed along a way."""

    HEIGHT = "height"
    SPEED = "speed"
    POWER = "power"
    HEART = "heart"


# What a sensor measured, by its column of the line. One more needs its line here, its words in
# `totals.py`, and something that says when to believe it.
SENSORS = {"powers": Measured.POWER, "hearts": Measured.HEART}


@dataclass(frozen=True)
class Series:
    """One thing along the way: metres above the sea, metres a second on the move, or watts.

    `changes` is how much of it there is to follow: 1 when it doubles, or goes up and down by one
    in ten."""

    what: Measured
    along: Floats = field(repr=False)
    values: Floats = field(repr=False)
    changes: float

    @property
    def from_nothing(self) -> bool:
        """Whether its zero is none of it. A height's is the sea."""
        return self.what is not Measured.HEIGHT

    @property
    def apart(self) -> Floats:
        """How far each place is from the usual, counted as `changes` is: of a height that is how
        steep it is, up or down."""
        if self.what is Measured.HEIGHT:
            return np.asarray(np.gradient(self.values, self.along) / _STEEP)
        usual = float(np.median(self.values))
        return self.values / usual - 1 if usual > 0 else np.zeros_like(self.values)

    def at(self, metre: float) -> float:
        return float(np.interp(metre, self.along, self.values))


def measured_on(
    course: Course,
    lines: Sequence[Line],
    *,
    sure_length: bool,
    always: Measured | None = None,
    effort: bool = False,
) -> list[Series]:
    """The two of all that can be trusted that change the most, the first of them first. What says little is there too, but no flat line.
    `always` is one of the two whenever it is known. A ride or run pairs it with
    power, then heart rate if power is missing."""
    found: list[Series] = []
    if course.altitudes is not None:
        found += _heights(course, all(climb_of(line) is not None for line in lines))
    # A speed is made of the same positions as the length.
    if sure_length:
        found += _efforts(Measured.SPEED, course, course.speed)
    for sensor in course.sensed:
        found += _efforts(SENSORS[sensor], course, partial(course.mean, sensor))
    if not found:
        return []
    found.sort(key=lambda series: -series.changes)
    first = next((series for series in found if series.what is always), found[0])
    others = [series for series in found if series is not first]
    # The same shape twice says one thing: what goes another way comes before it.
    others.sort(key=lambda series: _alike(series, first))
    if effort:
        sensor = Measured.POWER if "powers" in course.sensed else Measured.HEART
        others.sort(key=lambda series: series.what is not sensor)
    return sorted([first, *others[: _AT_ONCE - 1]], key=lambda series: -series.changes)


def _alike(one: Series, other: Series) -> bool:
    return bool(np.corrcoef(one.values, other.values)[0, 1] >= _SAME_SHAPE)


def _heights(course: Course, sure: bool) -> Iterator[Series]:
    assert course.altitudes is not None
    along, before, after = _windows(course)
    area = np.append(
        0.0,
        np.cumsum((course.altitudes[1:] + course.altitudes[:-1]) / 2 * np.diff(course.along)),
    )
    mean = np.interp(after, course.along, area) - np.interp(before, course.along, area)
    heights = mean / (after - before)
    rise = float(np.ptp(heights))
    jumps = float(np.abs(course.altitudes - np.interp(course.along, along, heights)).max())
    if rise < _FLAT_M or not (sure or rise >= _OVER_JUMPS * jumps):
        return
    series = Series(Measured.HEIGHT, along, heights, 0.0)
    low, high = np.percentile(series.apart, (LOW, HIGH))
    yield replace(series, changes=float(high - low))


def _efforts(
    what: Measured, course: Course, between: Callable[[float, float], float]
) -> Iterator[Series]:
    """What somebody did, from what they did `between` two places."""
    along, before, after = _windows(course)
    values = np.array([between(*window) for window in zip(before, after, strict=True)])
    # Where nobody moved or nothing is known, it is as it was on either side. Nobody who moves has
    # no speed, but somebody who rolls has no power.
    known = values > 0 if what is Measured.SPEED else np.isfinite(values)
    if not known.any():
        return
    values = _calmed(np.interp(along, along[known], values[known]))
    low, usual, high = np.percentile(values, (LOW, 50, HIGH))
    if usual > 0 and high - low >= _FLAT * usual:
        yield Series(what, along, values, float((high - low) / usual))


def _calmed(values: Floats) -> Floats:
    """The same without the corners of its windows: an effort eases, it has no steps."""
    weights = np.array([1.0, 2.0, 3.0, 4.0, 3.0, 2.0, 1.0])
    padded = np.pad(values, len(weights) // 2, mode="edge")
    return np.convolve(padded, weights / weights.sum(), mode="valid")


def _windows(course: Course) -> tuple[Floats, Floats, Floats]:
    """Places along the way, and the part around each that says what it was like there."""
    around = min(max(course.length * _AROUND_SHARE, _AROUND_M), course.length / 2)
    along = np.linspace(0.0, course.length, _PLACES)
    before = np.clip(along - around / 2, 0.0, course.length)
    return along, before, np.clip(along + around / 2, 0.0, course.length)
