"""The moments inside a drawn unit, on the music's beats.

A group is one clip to the film: its joins land on the beat like any other shot's
(`beat_cuts`). What happens inside it (each picture coming in, all of them leaving) is planned
in beats too, and those are counted here on the song's real ones, once the joins have settled.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np

# A moment falls on a beat, on the next one when it is between two. Those planned closer than a
# beat, or too many for the unit's beats, fall on halves, then quarters.
_PARTS = (1, 2, 4)
_ROUNDING = 1e-6


@dataclass(frozen=True)
class UnitMoments:
    """When things happen in a unit: planned as offsets of `beats` beats, held in seconds.

    `least_seconds` is the shortest the unit may be made. `at` is each offset in seconds from
    the clip's first frame.
    """

    beats: float = 0.0
    offsets: tuple[float, ...] = ()
    least_seconds: float = 0.0
    at: tuple[float, ...] = ()

    def spread(self, seconds: float) -> UnitMoments:
        """The moments of a unit this long when no beat is known: evenly, as planned."""
        return replace(self, at=tuple(seconds * offset / self.beats for offset in self.offsets))

    def on_beats(
        self,
        clip_start: float,
        seconds: float,
        joins: tuple[float, float],
        beats: Sequence[float],
        *,
        opens: bool = False,
        head: float = 0.0,
    ) -> UnitMoments:
        """The moments on the song's beats, for a clip that starts there in the film.

        `joins` are the film's times of the join into the unit and the one out of it. A unit
        that `opens` the film shows its first pictures at once, not on the first beat: a title
        may already have played its first `head` seconds.
        """
        if not self.offsets or not beats:
            return self
        times = np.array(sorted(beats))
        first, last = (int(np.argmin(np.abs(times - join))) for join in joins)
        if last <= first:
            return self.spread(head + seconds)
        wanted = [offset * (last - first) / self.beats for offset in self.offsets]
        counted = first + np.array(_counted(self.offsets, wanted, last - first))
        landed = np.interp(counted, np.arange(len(times)), times) - clip_start + head
        at = np.clip(landed, 0.0, head + seconds)
        if opens:
            at[np.array(self.offsets) == 0] = 0.0
        return replace(self, at=tuple(float(moment) for moment in at))


def _counted(offsets: Sequence[float], wanted: Sequence[float], length: int) -> list[float]:
    """The moments on whole beats of a unit this long, or on the largest part of one that keeps
    them apart. `wanted` is where the planned `offsets` fall in it."""
    order = sorted(set(wanted))
    apart = max(_closest(offsets), _closest(wanted))
    for parts in _PARTS:
        scaled = [moment * parts for moment in order]
        places: list[int] | None = [math.ceil(moment - _ROUNDING) for moment in scaled]
        if len(set(places or ())) < len(order):
            close = apart * parts < 1 - _ROUNDING
            places = None if close else _places_apart(scaled, length * parts)
        if places is not None:
            at = dict(zip(order, places, strict=True))
            return [at[moment] / parts for moment in wanted]
    # A burst runs through its beats faster than any part of them.
    return list(wanted)


def _closest(moments: Sequence[float]) -> float:
    return min((after - before for before, after in pairwise(sorted(set(moments)))), default=1.0)


def _places_apart(wanted: list[float], length: int) -> list[int] | None:
    """A whole place of its own for each rising moment, from 0 to `length`, moving them the least.

    What stands between two moments, or after the last, never loses as much as one place. None
    when the places are too few for that.
    """
    stands = [math.floor(b - a + _ROUNDING) for a, b in pairwise([*wanted, float(length)])]
    # For each place the last moment may have: how far it moved them all, and where they are.
    ways: dict[int, tuple[float, list[int]]] = {
        place: (abs(place - wanted[0]), [place])
        for place in range(length + 1)
        if place == 0 or wanted[0] > 0
    }
    for moment, stood in zip(wanted[1:], stands, strict=False):
        ways = {
            place: min(before)
            for place in range(length + 1)
            if (
                before := [
                    (moved + abs(place - moment), [*places, place])
                    for last, (moved, places) in ways.items()
                    if place - last >= max(1, stood)
                ]
            )
        }
    whole = [way for place, way in ways.items() if length - place >= stands[-1]]
    return min(whole)[1] if whole else None
