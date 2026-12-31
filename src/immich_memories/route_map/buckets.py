"""The steps from slow to fast, or from easy to hard, that a way is drawn in: a map shows where it
was fast, and its graph the same in the same shades.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Self

import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.series import Series
from immich_memories.tracks.line import Floats

__all__ = ["STEPS", "Buckets"]

# As many shades of one ink as can be told apart on a phone.
STEPS = 4
# A shorter part than this, of the whole way, is a speck and no part.
_SHORTEST = 1 / 40


@dataclass(frozen=True)
class Buckets:
    """The step at each place along the way, 0 for the slowest. A quarter of this very way is in
    each, whatever is fast for others."""

    along: Floats = field(repr=False)
    steps: NDArray[np.intp] = field(repr=False)

    @classmethod
    def of(cls, series: Series) -> Self:
        borders = np.quantile(series.values, np.arange(1, STEPS) / STEPS)
        steps = np.searchsorted(borders, series.values, side="right")
        return cls(series.along, _without_specks(steps, round(len(steps) * _SHORTEST)))

    def at(self, along: Floats) -> NDArray[np.intp]:
        nearest = np.interp(along, self.along, np.arange(len(self.along)))
        return self.steps[np.rint(nearest).astype(np.intp)]


def _without_specks(steps: NDArray[np.intp], shortest: int) -> NDArray[np.intp]:
    """Each part too short to see becomes the one beside it that is most like it."""
    steps = steps.copy()
    while True:
        edges = np.flatnonzero(np.diff(steps)) + 1
        starts, ends = np.append(0, edges), np.append(edges, len(steps))
        long = ends - starts
        which = int(np.argmin(long))
        if len(long) == 1 or long[which] > shortest:
            return steps
        beside = [int(steps[at]) for at in (starts[which] - 1, ends[which]) if 0 <= at < len(steps)]
        own = int(steps[starts[which]])
        steps[starts[which] : ends[which]] = min(beside, key=lambda step: abs(step - own))
