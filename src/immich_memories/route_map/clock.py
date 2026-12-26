"""The time a route is told in: the recording's own, with its long stops shortened.

A marker that goes through it at one speed is slow where somebody was slow, uphill, and fast
where they were fast. Told by the distance alone, every hour of a day looks the same.
"""

from __future__ import annotations

import numpy as np

from immich_memories.tracks.line import Floats, Line, metres_between

# Whether somebody moves is read over this many seconds: a device that lies still draws a tangle.
_STEP_S = 10.0
_STILL_M_S = 0.3
# A stop counts for this much of the time on the way at most: a lunch is a breath of the film.
SHORTENED_SHARE = 0.02
# Faster than anything on a route: such a line has no times of its own, only an order.
_NO_TIMES_M_S = 100.0


def clock_of(line: Line) -> Floats:
    """The seconds that count, at every point of a line. Without times, its metres instead."""
    metres = line.metres
    if line.seconds <= 0 or metres / line.seconds > _NO_TIMES_M_S:
        return line.along()
    at = np.linspace(line.start, line.end, max(2, round(line.seconds / _STEP_S) + 1))
    latitudes = np.interp(at, line.times, line.latitudes)
    longitudes = np.interp(at, line.times, line.longitudes)
    gone = metres_between(latitudes[:-1], longitudes[:-1], latitudes[1:], longitudes[1:])
    seconds = np.diff(at)
    still = gone < _STILL_M_S * seconds
    longest = SHORTENED_SHARE * float(seconds[~still].sum())
    changes = np.flatnonzero(np.diff(still)) + 1
    for stretch in np.split(np.arange(len(still)), changes):
        if still[stretch[0]] and (whole := float(seconds[stretch].sum())) > longest:
            seconds[stretch] *= longest / whole
    return np.interp(line.times, at, np.concatenate(([0.0], np.cumsum(seconds))))
