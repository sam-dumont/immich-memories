"""How long somebody was on the move, without the stops, where that can be believed."""

from __future__ import annotations

import numpy as np

from immich_memories.tracks.line import Floats, Line, metres_between
from immich_memories.tracks.measuring import FASTEST_M_S, calm_line, holes_in
from immich_memories.tracks.rules import SportFamily

__all__ = ["device_timer", "moving_clock", "moving_seconds", "top_speed"]

# Slower than this, in metres a second, is standing.
_STANDING = 0.6
# A slow climb on foot looks like standing, and a lift like going.
_CANT_BE_TOLD = {SportFamily.FOOT, SportFamily.SKI}
# Whether somebody moves is read from where they are this many seconds later.
_WINDOW_S = 20
_CALM_S = 5.0
_MISSING = 0.02
# A top speed is held for this many calm steps.
_HELD = 3
# The device's timer fits when it ran no longer than the outing, and not much shorter than the
# positions move.
_TIMER_OVER, _TIMER_UNDER = 1.01, 0.9


def device_timer(line: Line, sport: SportFamily, timer: float | None) -> float | None:
    """Check the timer before using it to decide the sport, even on a short recording."""
    if not timer or timer > _TIMER_OVER * line.seconds or timer * FASTEST_M_S < line.metres:
        return None
    if sport not in _CANT_BE_TOLD and timer <= _TIMER_UNDER * moving_clock(line, sport)[1][-1]:
        return None
    return timer


def moving_seconds(line: Line, sport: SportFamily, timer: float | None = None) -> float | None:
    """The seconds on the way without the stops, by the device's `timer` when it fits."""
    if sport in _CANT_BE_TOLD:
        return None
    if (known := device_timer(line, sport, timer)) is not None:
        return known
    moved = float(moving_clock(line, sport)[1][-1])
    steps = line.steps()
    missing = float(steps[holes_in(line)].sum()) / max(float(steps.sum()), 1.0)
    return None if missing > _MISSING else moved


def top_speed(line: Line) -> float | None:
    """The metres a second somebody held for a while. A position that jumps is fast for one step,
    and what wasn't recorded says nothing."""
    times, latitudes, longitudes = calm_line(line, _CALM_S)
    if len(times) <= _HELD:
        return None
    speeds = (
        metres_between(latitudes[:-1], longitudes[:-1], latitudes[1:], longitudes[1:]) / _CALM_S
    )
    for hole in np.flatnonzero(holes_in(line)):
        speeds[(times[1:] > line.times[hole]) & (times[:-1] < line.times[hole + 1])] = 0.0
    return float(np.lib.stride_tricks.sliding_window_view(speeds, _HELD).min(axis=1).max())


def moving_clock(line: Line, sport: SportFamily) -> tuple[Floats, Floats]:
    """Moments of a line, and the seconds on the move up to each: those of all windows that get
    anywhere. Where nobody can tell (`_CANT_BE_TOLD`), every second counts."""
    whole = np.array([line.start, line.end])
    if sport in _CANT_BE_TOLD:
        return whole, whole - line.start
    times, latitudes, longitudes = calm_line(line, _CALM_S)
    at = np.arange(0, len(latitudes), int(_WINDOW_S / _CALM_S))
    apart = metres_between(
        latitudes[at[:-1]], longitudes[at[:-1]], latitudes[at[1:]], longitudes[at[1:]]
    )
    moves = np.atleast_1d(apart) / _WINDOW_S >= _STANDING
    if not len(moves):
        return whole, np.zeros(2)
    so_far = np.concatenate(([0.0], np.cumsum(moves * float(_WINDOW_S))))
    # What is left after the last whole window goes with it.
    rest = max(0.0, line.seconds - len(moves) * _WINDOW_S)
    end = so_far[-1] + (rest if moves[-1] else 0.0)
    return np.append(times[at], line.end), np.append(so_far, end)
