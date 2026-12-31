"""How hard somebody worked, where a recording can be believed about it.

A second without pedalling is a second of nothing and counts; a second the sensor was silent isn't
one, and doesn't.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from immich_memories.tracks.line import Floats, Line

__all__ = ["mean_of", "mean_power", "seconds_of", "told_power"]

# Power on fewer points than this says too little of the way.
_KNOWN = 0.9
# A point stands for the time to the next one, but not for a pause.
_HELD_S = 10.0
# How far the points may be from the average the device wrote itself, as a share of it.
_AGREES = 0.05
# Watts a person can reach for a moment, and the averages of an outing. Outside of them it was
# written in another unit, or is no power at all.
_MOST_W, _ON_AVERAGE_W = 3000.0, (10.0, 1000.0)


def seconds_of(line: Line) -> Floats:
    """The seconds each point stands for."""
    return np.minimum(np.diff(line.times, append=line.times[-1:]), _HELD_S)


def mean_power(line: Line) -> float | None:
    """The average watts of a line, None where too little is known or nobody pedalled."""
    return mean_of(line, "powers")


def mean_of(line: Line, name: str) -> float | None:
    """The average of a sensor, by the time each point stands for."""
    values = getattr(line, name)
    known = np.isfinite(values)
    if not len(line) or known.mean() < _KNOWN:
        return None
    seconds = seconds_of(line)[known]
    came_to = float((values[known] * seconds).sum())
    return came_to / float(seconds.sum()) if came_to > 0 else None


def told_power(line: Line, average: float | None) -> Line:
    """The line with its power, made to come to the average the device says. Without, when they are
    too far apart, for nobody can tell which is wrong, or when it can't be watts."""
    line = replace(line, powers=np.where(line.powers <= _MOST_W, line.powers, np.nan))
    if (mean := mean_power(line)) is None:
        return line
    told = mean if average is None else average
    least, most = _ON_AVERAGE_W
    believed = least <= mean <= most and abs(mean - told) <= _AGREES * told
    return replace(line, powers=line.powers * (told / mean if believed else np.nan))
