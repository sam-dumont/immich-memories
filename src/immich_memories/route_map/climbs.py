"""The climbs of a way that have a name. The heights come first: a name only goes to a climb that
is there, where the name belongs, and to none when two could be meant.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import ON_IT, Passed

__all__ = ["Climb", "named_climbs"]

# A way that rises less than this for a metre isn't climbing, nor is one that rises less in all.
_CLIMBS, _LEAST_M = 0.03, 20.0
# Metres along the way from a top to the highest point near it, and the share of its climb that can
# still follow. A road over a pass often climbs on a little.
_AT_THE_TOP, _CLIMBS_ON = 400.0, 0.15
# Two heights of one place: a sensor drifts and a map rounds.
_AS_HIGH = 60.0
# The same height, for a place whose point is not on the way itself, or for the end of two climbs.
_THE_SAME = 30.0
# Coming down by this share of what it climbs after ends the climb before.
_COMES_DOWN = 0.25
# Of two names for one climb the first is right when the other is this many metres further off.
_CLEARLY_NEARER = 60.0
# What a road goes to but not over: a pass or a hill has the name first.
_BESIDE = {"mountain", "resort"}
# How far from its point a hill or a steep road can begin or end.
_ITS_LENGTH = 2_500.0


class Climb(NamedTuple):
    name: str
    since: float
    until: float
    rise: float
    # Metres above the sea where it ends.
    top: float = 0.0
    links: int = 0


def named_climbs(course: Course, passed: Sequence[Passed]) -> list[Climb]:
    """Each climb with the name of where it ends: of the pass or hill there, else of the mountain.
    The nearest one wins, and none when two are about as near."""
    heights = course.altitudes
    if heights is None:
        return []
    found = [(each, climb) for each in passed if (climb := _climb(course.along, heights, each))]
    named = [
        climb
        for number, (each, climb) in enumerate(found)
        if not any(
            _overlap(climb, other)
            and (at < number if other.name == climb.name else _rather(rival, other, each, climb))
            for at, (rival, other) in enumerate(found)
            if at != number
        )
    ]
    return sorted(named, key=lambda climb: climb.since)


def _rather(rival: Passed, other: Climb, each: Passed, climb: Climb) -> bool:
    """Whether another name on the same climb speaks against this one."""
    # A shorter name may also be part of the longer one.
    if rival.name in each.name or each.name in rival.name:
        return rival.away < each.away
    if abs(other.top - climb.top) > _THE_SAME:
        return other.top > climb.top
    if (beside := bool(each.kinds & _BESIDE)) != bool(rival.kinds & _BESIDE):
        return beside
    if (rival.height is None) != (each.height is None):
        return each.height is None
    return rival.rough or rival.away < each.away + _CLEARLY_NEARER


def _climb(along: np.ndarray, heights: np.ndarray, to: Passed) -> Climb | None:
    if to.kinds <= {"cobbles", "circuit"}:
        return None
    parts = _up_to(along, heights, to)
    if parts is None and "climb" in to.kinds:
        parts = _over(along, heights, to)
    if parts is None:
        return None
    low, high = np.interp(parts, along, heights)
    if high - low < max(_LEAST_M, _CLIMBS * (parts[1] - parts[0])):
        return None
    return Climb(to.name, *parts, float(high - low), float(high), to.links)


def _overlap(one: Climb, other: Climb) -> bool:
    return min(one.until, other.until) > max(one.since, other.since)


def _up_to(along: np.ndarray, heights: np.ndarray, top: Passed) -> tuple[float, float] | None:
    """From where a way climbs to a top, when it really gets there."""
    near = np.flatnonzero(np.abs(along - top.along) <= _AT_THE_TOP)
    highest = near[np.argmax(heights[near])]
    sure = top.height is not None and (top.away <= ON_IT or "resort" in top.kinds)
    apart = _AS_HIGH if sure else _THE_SAME
    height = np.interp(top.along, along, heights) if top.height is None else top.height
    if abs(heights[highest] - height) > apart:
        return None
    parts = _from(along, heights, 0, int(highest))
    if parts is None:
        return None
    # From there until it comes down for real, for as long as the climb itself.
    long = along[highest] + parts[1] - parts[0]
    after = heights[highest : int(np.searchsorted(along, long)) + 1]
    comes_down = np.maximum.accumulate(after) - after > _LEAST_M
    follows = after[: int(np.argmax(comes_down))] if comes_down.any() else after
    climbed = heights[highest] - np.interp(parts[0], along, heights)
    if follows.max() - heights[highest] > _CLIMBS_ON * climbed:
        return None
    return parts


def _over(along: np.ndarray, heights: np.ndarray, hill: Passed) -> tuple[float, float] | None:
    """The climb that a point on a hill belongs to."""
    near = np.flatnonzero(np.abs(along - hill.along) <= _ITS_LENGTH)
    over = heights[near] - _CLIMBS * along[near]
    at = int(np.searchsorted(along[near], hill.along))
    # Up to the point from below, and on from there for as long as it climbs.
    first = int(np.argmin(over[: at + 1]))
    last = at + int(np.argmax(over[at:]))
    return (float(along[near[first]]), float(along[near[last]])) if last > first else None


def _from(
    along: np.ndarray, heights: np.ndarray, first: int, top: int
) -> tuple[float, float] | None:
    # Back from the top, until the way was a good deal higher before.
    back = heights[first : top + 1][::-1]
    lowest = np.minimum.accumulate(back)
    before = back - lowest > np.maximum(_LEAST_M, _COMES_DOWN * (back[0] - lowest))
    if before.any():
        first = top - int(np.argmax(before))
    over = heights[first : top + 1] - _CLIMBS * along[first : top + 1]
    start = first + int(np.argmin(over))
    return (float(along[start]), float(along[top])) if start < top else None
