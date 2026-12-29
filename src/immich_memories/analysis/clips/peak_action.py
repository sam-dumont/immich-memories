"""Where a video has a clear action, from how fast the heads in it get about, and when it peaks.

Somebody who runs, jumps, swings or is carried along keeps travelling for two seconds. A turn of the
head, a kick or a knock against the camera doesn't last, and is no action here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from immich_memories.analysis.clips.head_moves import RATE, HeadMove

__all__ = ["Action", "action_in"]

# Head heights a second that count, kept up over this many pictures, a head seen in most of them.
_FAST = 2.0
_LASTS = 2 * RATE
_SEEN = 0.8
# Somebody this many times larger than they began has come up to the camera.
_ARRIVES = 1.6
# Pictures from an action's start in which its peak is looked for, or an arrival is.
_PEAK = (8, 45)
_ARRIVAL = 50


@dataclass(frozen=True, slots=True)
class Action:
    """Seconds from the first picture; `strength` compares one action with another."""

    begins: float
    peaks: float
    strength: float


def action_in(moves: Sequence[HeadMove], pictures: int) -> Action | None:
    """The clearest action of one person in this many pictures, or None without one.

    Everybody is judged alone: in a crowd one head after another is the fastest or the nearest,
    and together they would look like somebody running up to the camera."""
    people: dict[int, list[HeadMove]] = {}
    for move in moves:
        people.setdefault(move.who, []).append(move)
    found = [action for one in people.values() if (action := _of_one(one, pictures)) is not None]
    return max(found, key=lambda action: action.strength, default=None)


def _of_one(moves: Sequence[HeadMove], pictures: int) -> Action | None:
    speed, height = np.full(pictures, np.nan), np.full(pictures, np.nan)
    for move in moves:
        speed[move.picture], height[move.picture] = move.speed, move.height
    lasting = [
        (float(np.nanmedian(speed[first : first + _LASTS])), first)
        for first in range(pictures - _LASTS)
        if np.isfinite(speed[first : first + _LASTS]).mean() > _SEEN
    ]
    best = max((fast for fast, _ in lasting), default=0.0)
    if best < _FAST:
        return None
    begins = next(first for fast, first in lasting if fast >= max(_FAST, 0.7 * best))
    near = _steadied(height)
    ahead = near[begins : begins + _ARRIVAL]
    grows = float(np.nanmax(ahead) / np.nanmin(ahead))
    if grows >= _ARRIVES:
        there = near[begins:] >= 0.9 * np.nanmax(ahead)
        peaks = begins + int(np.flatnonzero(there)[0])
    else:
        first = begins + _PEAK[0]
        peaks = first + int(np.nanargmax(speed[first : begins + _PEAK[1]]))
    return Action(begins / RATE, peaks / RATE, best * min(grows, 4.0))


def _steadied(height: np.ndarray) -> np.ndarray:
    """Each height as the median of the five around it, NaN where there are none."""
    around = [height[max(0, at - 2) : at + 3] for at in range(len(height))]
    return np.array([np.nanmedian(near) if np.isfinite(near).any() else np.nan for near in around])
