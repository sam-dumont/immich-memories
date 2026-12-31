"""A way in equal parts, a bar for each: how a steady effort is told. One that goes up and down
within its parts is a curve instead, for their means would hide it.
"""

from __future__ import annotations

import math
import random
from itertools import starmap
from typing import NamedTuple, Self

import numpy as np

from immich_memories.route_map.buckets import STEPS, Buckets
from immich_memories.route_map.course import Course
from immich_memories.route_map.series import HIGH, LOW, SAYS_NOTHING, Series
from immich_memories.tracks.line import Floats, Line
from immich_memories.tracks.measuring import holes_in
from immich_memories.tracks.routes import RouteDay

__all__ = ["Gone", "Split", "shades_of", "splits_of"]

# Metres of a part, and how many of them can be told apart in a small graph.
_LONG_M, _FEWEST, _MOST = (1_000.0, 5_000.0, 10_000.0), 5, 25
# So near to what says something, what the means hide can be told either way.
_CLOSE = 0.05
# What is left at the end has a bar of its own from this share of a whole one.
_A_REST = 0.2


class Split(NamedTuple):
    """One part of the way, from metre to metre along the course, and the mean of the effort. `step`
    is its shade, the darkest for the best part alone."""

    since: float
    until: float
    mean: float
    step: int


class Gone(NamedTuple):
    """How much of a day's length is over at each place along the course."""

    along: Floats
    metres: Floats

    @classmethod
    def of(cls, day: RouteDay, course: Course) -> Self:
        """A device that stood still while somebody went on has none of that part in its total."""
        line = Line.joined([piece.line for piece in day.pieces])
        steps = line.steps()
        counted = np.where(holes_in(line), 0.0, steps)
        steps = min((steps, counted), key=lambda each: abs(float(each.sum()) - day.metres))
        so_far = np.append(0.0, np.cumsum(steps))
        at = np.interp(line.times, course.times, course.along)
        return cls(at, so_far * day.metres / max(float(so_far[-1]), 1.0))

    def at(self, place: float) -> float:
        return float(np.interp(place, self.along, self.metres))

    def after(self, metres: float) -> float:
        """The place where so many metres are over."""
        return float(np.interp(metres, self.metres, self.along))


def splits_of(series: Series, course: Course, gone: Gone, seed: int) -> list[Split]:
    """The parts, none where they would hide too much or for a way too short or too long."""
    length = float(gone.metres[-1])
    long = next((each for each in _LONG_M if length / each <= _MOST), None)
    if long is None or length / long < _FEWEST:
        return []
    ends = [each * long for each in range(1, math.floor(length / long + 1e-6) + 1)]
    if length - ends[-1] >= _A_REST * long:
        ends.append(length)
    places = [0.0, *(gone.after(end) for end in ends[:-1]), course.length]
    pairs = list(zip(places, places[1:], strict=False))
    means = np.array(list(starmap(course.speed, pairs)))
    within = series.values - means[np.searchsorted(places[1:-1], series.along, side="right")]
    low, high = np.percentile(within, (LOW, HIGH))
    border = SAYS_NOTHING + random.Random(seed).uniform(-_CLOSE, _CLOSE)
    if high - low >= border * float(np.median(series.values)):
        return []
    return [
        Split(since, until, float(mean), step)
        for (since, until), mean, step in zip(pairs, means, _steps(means, series), strict=True)
    ]


def _steps(means: Floats, series: Series) -> list[int]:
    """The best part is the darkest. The others share the rest of the shades, when they differ
    enough to say something."""
    best = int(np.argmax(means))
    others = np.delete(means, best)
    borders = np.quantile(others, np.arange(1, STEPS - 1) / (STEPS - 1))
    steps = np.searchsorted(borders, means, side="right")
    if series.changes < SAYS_NOTHING:
        steps = np.ones(len(means), int)
    steps[best] = STEPS - 1
    return [int(step) for step in steps]


def shades_of(splits: list[Split], series: Series) -> Buckets:
    """The way in the shades of its parts."""
    which = np.searchsorted([split.until for split in splits[:-1]], series.along, side="right")
    return Buckets(series.along, np.array([split.step for split in splits])[which])
