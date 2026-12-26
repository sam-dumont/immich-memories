"""The moments inside a drawn unit, on the music's beats.

A group is one clip to the film: its joins land on the beat like any other shot's
(`beat_cuts`). What happens inside it (each picture coming in, all of them leaving) is planned
in beats too, and those are counted here on the song's real ones, once the joins have settled.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

# A moment falls on a beat; when two would fall on the same one, on halves, then quarters.
_PARTS = (1, 2, 4)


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
        counted = first + np.array(_counted(wanted))
        landed = np.interp(counted, np.arange(len(times)), times) - clip_start + head
        at = np.clip(landed, 0.0, head + seconds)
        if opens:
            at[np.array(self.offsets) == 0] = 0.0
        return replace(self, at=tuple(float(moment) for moment in at))


def _counted(wanted: Sequence[float]) -> list[float]:
    """The offsets on whole beats, or on the largest part of one that keeps them apart."""
    for parts in _PARTS:
        counted = [round(offset * parts) / parts for offset in wanted]
        if len(set(counted)) == len(set(wanted)):
            return counted
    # A burst runs through its beats faster than any part of them.
    return list(wanted)
