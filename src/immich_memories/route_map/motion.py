"""When everything on a route map moves, from the moments the film gives it.

A picture stands still from the moment it is in until it goes, and the map stands still under it.
All movement happens between two pictures, on the way in and on the way out. The marker moves at
one fraction of real time: it never eases, and never makes up for time.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Self

import numpy as np

from immich_memories.tracks.line import Floats

GROW_S = 0.35
# A picture is in, not on its way in, when its moment comes: this much of its growing is over.
GROWN = 0.6
SHRINK_S = 0.55
# A picture is looked at for this long, once it has landed, before anything else may move.
STILL_S = 2.0
# The marker is there a moment before its picture is in, so the eye is on the right place.
_EARLY_S = 0.3
_LEAST_WAY_S = 0.25
# The whole route is there to read before anything moves, and again at the end.
_READ_S = 0.9
_WHOLE_S = 1.2
_WHOLE_SHARE = 0.4


def ease(value: float) -> float:
    """From 0 to 1, starting and ending at rest."""
    value = min(1.0, max(0.0, value))
    return value * value * value * (value * (value * 6 - 15) + 10)


def between(time: float, start: float, end: float) -> float:
    """How far `time` is from `start` to `end`, eased."""
    return ease((time - start) / (end - start)) if end > start else float(time >= start)


def settle(value: float) -> float:
    """From 0 to 1, a touch past it and back: how a picture lands."""
    value = min(1.0, max(0.0, value)) - 1
    return 1 + 2.1 * value**3 + 1.1 * value**2


def mix(start: float, end: float, share: float) -> float:
    return start + (end - start) * share


@dataclass(frozen=True)
class Moments:
    """A map's moments, in seconds from its first frame.

    Each picture is in at `enters[i]` and starts to go at `goes[i]`. The camera comes down
    between `opens` and the first picture, and goes back up between `goes[-1]` and `rests`.
    """

    seconds: float
    opens: float
    enters: tuple[float, ...]
    goes: tuple[float, ...]
    rests: float

    @classmethod
    def of(cls, enters: Sequence[float], leaves: float, seconds: float) -> Self:
        """The moments around the ones the film gave: when pictures enter and when the last goes."""
        if not enters or list(enters) != sorted(enters) or not enters[-1] < leaves < seconds:
            raise ValueError("A route map needs its pictures in order, inside its own time")
        goes = [
            min(entered + (1 - GROWN) * GROW_S + STILL_S, following - SHRINK_S)
            for entered, following in pairwise(enters)
        ]
        rests = seconds - max(_WHOLE_S, _WHOLE_SHARE * (seconds - leaves))
        opens = min(_READ_S, 0.35 * enters[0])
        return cls(seconds, opens, tuple(enters), (*goes, leaves), max(leaves + 0.4, rests))

    def ridden(self, legs: Sequence[float]) -> tuple[Self, Ride]:
        """The marker's way for a route with these seconds up to its first picture, between
        them, and on to its end: at one fraction of real time all along. Where a leg needs less
        than its room, the marker waits at the picture, and the picture stays as long."""
        free = (self.opens, *self.goes)
        there = (*(at - _EARLY_S for at in self.enters), self.rests)
        room = [max(end - start, _LEAST_WAY_S) for start, end in zip(free, there, strict=True)]
        faster = max(leg / most for leg, most in zip(legs, room, strict=True)) or 1.0
        ways = [leg / faster for leg in legs]
        departs = [
            *(end - way for end, way in zip(there[:-1], ways[:-1], strict=True)),
            self.goes[-1],
        ]
        goes = [
            max(go, min(depart, following - SHRINK_S))
            for go, depart, following in zip(
                self.goes[:-1], departs[1:-1], self.enters[1:], strict=True
            )
        ]
        return replace(self, goes=(*goes, self.goes[-1])), Ride(tuple(departs), tuple(ways), faster)

    def height(self, time: float) -> float:
        """Where the camera is: 1 shows the whole route, 0 follows the marker."""
        down = between(time, self.opens, self.enters[0])
        return 1 - down + between(time, self.goes[-1], self.rests)

    def ways(self) -> list[tuple[float, float]]:
        """When the camera moves: down to the first picture, on to each next one, and back up."""
        return list(zip((self.opens, *self.goes), (*self.enters, self.rests), strict=True))


@dataclass(frozen=True)
class Ride:
    """When the marker sets off on each leg, how long it takes, and how many seconds of the
    route go by in one of the film."""

    departs: tuple[float, ...]
    ways: tuple[float, ...]
    faster: float

    def clock(self, times: Floats) -> Floats:
        """How many of the route's seconds have gone by at each time of the map."""
        gone = [
            np.clip(times - start, 0, way)
            for start, way in zip(self.departs, self.ways, strict=True)
        ]
        return self.faster * np.sum(gone, axis=0)


def flown(values: Floats, times: Floats, ways: Sequence[tuple[float, float]]) -> Floats:
    """A calm flight near the same values: at rest at both ends of every way, no bend between.

    What it follows takes every bend of a route at speed. On each way the flight is one eased
    curve with the one bulge that keeps it closest.
    """
    flight = values.copy()
    for start, end in ways:
        on = np.flatnonzero((times > start) & (times < end))
        if not len(on):
            continue
        share = (times[on] - start) / (end - start)
        first, last = np.interp([start, end], times, values)
        straight = first + (last - first) * share**3 * (share * (share * 6 - 15) + 10)
        bulge = (share * (1 - share)) ** 2
        aside = float(bulge @ (values[on] - straight) / (bulge @ bulge))
        flight[on] = straight + aside * bulge
    return flight
