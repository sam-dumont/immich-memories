"""How far, how high, how long and how fast: the numbers a route map may show.

They are worked out here once, for a day and for a whole journey. What a recording doesn't say
is None, and is then not shown: a flat day and one without altitudes are two different things.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from immich_memories.tracks.line import Line, metres_between
from immich_memories.tracks.rules import SportFamily

# Altitudes on fewer points than this say too little of the climbing.
_HEIGHTS_KNOWN = 0.9
# Heights are averaged over this much of the way: a sensor's noise is gone, a hill is not.
_SMOOTHED_M = 200.0
_STEP_M = 20.0
# Whether somebody moves is read from where they are this many seconds later, not from the way
# there: a device that lies still draws a small tangle, and its length would count as walking.
_WINDOW_S = 20.0
_MOVING_M_S = 0.3
# Faster than anything on a route: such a line has no clock of its own, only an order.
_NO_CLOCK_M_S = 100.0
_BY_PACE = frozenset({SportFamily.RUN, SportFamily.FOOT})


@dataclass(frozen=True, slots=True)
class Figures:
    """Metres and seconds. `elapsed` counts the stops, `moving` doesn't. `by_pace` is for who
    says how fast in minutes a kilometre: on foot, not on a bicycle."""

    metres: float
    climb: float | None
    elapsed: float | None
    moving: float | None
    by_pace: bool = False

    @property
    def speed(self) -> float | None:
        """The average while moving."""
        return self.metres / self.moving if self.moving else None


def figures_of(pieces: Sequence[Line], sport: SportFamily) -> Figures:
    """The figures of one day. Between two pieces only the time goes on."""
    metres = sum(line.metres for line in pieces)
    elapsed = pieces[-1].end - pieces[0].start
    known = min(float(np.isfinite(line.altitudes).mean()) for line in pieces)
    timed = elapsed > 0 and metres / elapsed < _NO_CLOCK_M_S
    return Figures(
        metres,
        sum(_climb(line) for line in pieces) if known >= _HEIGHTS_KNOWN else None,
        elapsed if timed else None,
        sum(_moving(line) for line in pieces) if timed else None,
        sport in _BY_PACE,
    )


def together(days: Iterable[Figures]) -> Figures:
    """Several days as one; what one of them doesn't say, the total doesn't either."""
    days = list(days)
    return Figures(
        sum(day.metres for day in days),
        _sum(day.climb for day in days),
        _sum(day.elapsed for day in days),
        _sum(day.moving for day in days),
        all(day.by_pace for day in days),
    )


def _sum(values: Iterable[float | None]) -> float | None:
    values = list(values)
    known = [value for value in values if value is not None]
    return sum(known) if len(known) == len(values) else None


def _climb(line: Line) -> float:
    """Metres gained along the way; what a sensor does while nobody moves isn't on it."""
    known = np.isfinite(line.altitudes)
    along = line.along()
    at = np.arange(0.0, along[-1] + _STEP_M, _STEP_M)
    heights = np.interp(at, along[known], line.altitudes[known])
    beside = round(_SMOOTHED_M / _STEP_M / 2)
    kernel = np.full(2 * beside + 1, 1 / (2 * beside + 1))
    calm = np.convolve(np.pad(heights, beside, mode="edge"), kernel, mode="valid")
    return Line(at, at, at, calm).climb


def _moving(line: Line) -> float:
    """The seconds of a line in which it gets somewhere."""
    windows = max(1, round(line.seconds / _WINDOW_S))
    at = np.linspace(line.start, line.end, windows + 1)
    # In a hole of the recording nothing says when the way was made: it counts as one step.
    after = np.searchsorted(line.times, at)
    held = np.append(True, np.diff(after) > 0)
    at = at[held | np.append(held[1:], True)]
    latitudes = np.interp(at, line.times, line.latitudes)
    longitudes = np.interp(at, line.times, line.longitudes)
    metres = metres_between(latitudes[:-1], longitudes[:-1], latitudes[1:], longitudes[1:])
    seconds = np.diff(at)
    return float(seconds[metres >= _MOVING_M_S * seconds].sum())
