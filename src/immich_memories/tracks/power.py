"""How hard somebody worked, where a recording can be believed about it.

A second without pedalling is a second of nothing and counts; a second the sensor was silent isn't
one, and doesn't.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from immich_memories.tracks.climbing import heights_jump
from immich_memories.tracks.line import Floats, Line
from immich_memories.tracks.rules import TOP_KMH, SportFamily

__all__ = ["mean_of", "mean_power", "power_for_map", "seconds_of", "told_power"]

# Power on fewer points than this says too little of the way.
_KNOWN = 0.9
# A point stands for the time to the next one, but not for a pause.
_HELD_S = 10.0
# How far the points may be from the average the device wrote itself, as a share of it.
_AGREES = 0.05
# Watts a person can reach for a moment, and the averages of an outing. Outside of them it was
# written in another unit, or is no power at all.
_MOST_W, _ON_AVERAGE_W = 3000.0, (10.0, 1000.0)


# A light rider, an ordinary road bike and still air. This checks a sensor, never supplies watts.
_WEIGHT_N = (55 + 10) * 9.81
_ROLLING = 0.004
_DRAG = 0.5 * 1.2 * 0.32  # air density and frontal area times drag coefficient
_DRIVE = 0.97
_CYCLING = {
    "cycling",
    "bike",
    "biking",
    "ride",
    "road_cycling",
    "mountain_biking",
    "gravel_cycling",
}


def power_for_map(line: Line, sport: str, detail: str) -> Line:
    """Hide a recording's power only below 35 W and half a light cyclist's estimate. Never drop coasting
    points individually, nor judge a motor-assisted ride by the rider's watts."""
    if sport not in _CYCLING or detail.startswith(("e_", "ebike", "electric")):
        return line
    watts = mean_power(line)
    if watts is None or watts >= 35 or watts >= _road_watts(line) / 2 or _climbed(line):
        return line
    zones = line.zones
    if zones and zones.of == "powers":
        zones = None
    return replace(line, powers=np.full_like(line.powers, np.nan), zones=zones)


def _road_watts(line: Line) -> float:
    """Rolling resistance, air and net ascent over the time the sensor reported on.
    Air costs the cube of speed. Smooth over ten seconds first so GPS jitter costs little."""
    elapsed = np.diff(line.times)
    speed = line.steps() / elapsed
    known = np.isfinite(line.powers[:-1]) & (speed <= TOP_KMH[SportFamily.RIDE] / 3.6)
    seconds = seconds_of(line)[:-1] * known
    _, groups = np.unique((line.times[:-1] - line.start) // _HELD_S, return_inverse=True)
    time = np.bincount(groups, weights=seconds)
    distance = np.bincount(groups, weights=speed * seconds)
    moving = time > 0
    if not moving.any():
        return 0.0
    speed = distance[moving] / time[moving]
    work = float(np.sum(distance[moving] * (_WEIGHT_N * _ROLLING + _DRAG * speed**2)))
    heights = line.altitudes
    if np.isfinite(heights).all() and not heights_jump(heights, line.along()):
        # Descending pays back some of the work. Counting every climb would charge it twice.
        work += _WEIGHT_N * float(np.sum(np.diff(heights) * seconds / elapsed))
    return work / float(seconds.sum()) / _DRIVE


def _climbed(line: Line) -> bool:
    """A sustained climb can confirm the meter on a ride spent mostly coasting or drafting.
    Compare the work on two minutes uphill with lifting rider and bike that far."""
    heights = line.altitudes
    if not np.isfinite(heights).any() or heights_jump(heights, line.along()):
        return False
    # Sample every half minute, on the recorded clock. A pause cannot fill a window.
    _, start = np.unique((line.times - line.start) // 30, return_index=True)
    end = np.searchsorted(line.times, line.times[start] + 120).clip(max=len(line) - 1)
    elapsed = line.times[end] - line.times[start]
    rise = heights[end] - heights[start]
    along = line.along()
    distance = along[end] - along[start]
    uphill = (rise >= 20) & (rise >= 0.03 * distance) & (distance > 0) & (elapsed >= 120)
    seconds = np.where(np.isfinite(line.powers), seconds_of(line), 0.0)
    known = np.cumsum(seconds) - seconds
    work = np.nancumsum(line.powers * seconds)
    # Each reading stands for the time following it.
    work = np.insert(work, 0, 0.0)
    covered = known[end] - known[start] >= _KNOWN * elapsed
    credible = work[end] - work[start] >= _WEIGHT_N * rise
    return bool(np.any(uphill & covered & credible))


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
