"""How long a recorded way is, and whether that can be believed.

Adding up every step of a recording makes a way on foot too long: a position is off by metres,
and somebody who walks slowly draws a zigzag. A device knows better, so its own total goes first,
as long as the line roughly agrees with it. Without one the way is measured twice, every step and
on a calmer line, and where the two differ nobody can say which is right.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from immich_memories.tracks.line import Floats, Line, metres_between

# The calmer line: each position the middle one of this many, then one every so many seconds.
_MIDDLE_OF = 5
_EVERY_S = 5.0
# The way between two points this far apart in time and place wasn't recorded.
_HOLE_S, _HOLE_M = 30.0, 100.0
# Even the general case includes flights. Keep room for those up to the speed of sound.
FASTEST_M_S = 350.0
# A line may be this much shorter or longer than the device's total, holes aside.
_SHORTER, _LONGER = 0.04, 0.05
# Without a total: how much may be missing, and how far the two measurements may differ.
_MISSING = 0.02
_DIFFERS, _DIFFERS_ON_FOOT = 0.05, 0.15


class Source(StrEnum):
    """Who says how long the way is. A doubtful length sorts routes and is never shown."""

    DEVICE = "device"
    LINE = "line"
    DOUBTFUL = "doubtful"


@dataclass(frozen=True)
class Way:
    """The length of a line."""

    metres: float
    source: Source


def holes_in(line: Line) -> np.ndarray:
    """Which steps of a line cross a part that wasn't recorded."""
    return (np.diff(line.times) > _HOLE_S) & (line.steps() > _HOLE_M)


def calm_line(line: Line, every: float = _EVERY_S) -> tuple[Floats, Floats, Floats]:
    """Times, latitudes and longitudes without the shaking of a position."""
    times = np.arange(line.start, line.end + 1, every)
    return (
        times,
        np.interp(times, line.times, _middles(line.latitudes)),
        np.interp(times, line.times, _middles(line.longitudes)),
    )


def way_of(line: Line, *, walked: bool, total: float | None = None) -> Way:
    """How long a line is. `total` is what the device says."""
    steps = line.steps()
    every_step = float(steps.sum())
    # A jump can survive smoothing and be counted by the device too.
    if np.any(steps > FASTEST_M_S * np.diff(line.times)):
        return Way(every_step, Source.DOUBTFUL)
    _, latitudes, longitudes = calm_line(line)
    calm = float(
        metres_between(latitudes[:-1], longitudes[:-1], latitudes[1:], longitudes[1:]).sum()
    )
    missing = float(steps[holes_in(line)].sum()) / max(every_step, 1.0)
    # The true way is between the two, and a device may have counted a hole or not.
    least, most = sorted((calm, every_step))
    # Allow for holes against what the line measured. A sparse line can be all holes,
    # so subtracting that share of the device total would let any number through.
    fits = total and most * (1 + missing) >= (1 - _SHORTER) * total
    if total and fits and least * (1 - missing) <= (1 + _LONGER) * total:
        return Way(total, Source.DEVICE)
    metres = calm if walked else every_step
    differs = abs(every_step - calm) / max(calm, 1.0)
    # A total that the line contradicts leaves two answers, and none to choose.
    sure = (
        not total and missing <= _MISSING and differs <= (_DIFFERS_ON_FOOT if walked else _DIFFERS)
    )
    return Way(metres, Source.LINE if sure else Source.DOUBTFUL)


def together(sources: Iterable[Source]) -> Source:
    """Who says how long several ways are together: the least certain of them."""
    found = set(sources)
    return next((each for each in (Source.DOUBTFUL, Source.LINE) if each in found), Source.DEVICE)


def _middles(values: Floats) -> Floats:
    beside = _MIDDLE_OF // 2
    if len(values) <= beside:
        return values
    padded = np.pad(values, beside, mode="symmetric")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, _MIDDLE_OF), axis=1)
