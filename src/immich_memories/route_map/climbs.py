"""The climbs of a way that have a name. The heights come first: a name only goes to a climb that
is there, where the name belongs, and to none when two could be meant.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import ON_IT, Passed
from immich_memories.route_map.stretches import NEAR_M

__all__ = ["Climb", "detected_climbs", "fallback_climbs", "named_climbs", "piece_at", "reached_top"]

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
    # A mapped road carries a climb without giving it an official name.
    kind: str = ""


def detected_climbs(course: Course) -> list[Climb]:
    """Find rises to local tops, including the last point. Never climb across a recording gap."""
    if course.altitudes is None:
        return []
    found: list[Climb] = []
    for piece in np.split(np.arange(len(course.along)), course.starts[1:]):
        along, heights = course.along[piece], course.altitudes[piece]
        rising = np.diff(heights) > 0
        tops = np.flatnonzero(rising & ~np.append(rising[1:], False)) + 1
        # A small dip on the way up can put several tops on the same climb.
        for top in tops[np.argsort(-heights[tops], kind="stable")]:
            parts = _ascent(along, heights, int(top))
            climb = _measured(along, heights, parts)
            if climb and not any(_overlap(climb, other) for other in found):
                found.append(climb)
    return sorted(found, key=lambda climb: climb.since)


def piece_at(course: Course, along: float) -> slice:
    """Keep the climb and the point it goes to on one recorded line."""
    starts = course.along[list(course.starts)]
    index = int(np.searchsorted(starts, along, side="right")) - 1
    end = course.starts[index + 1] if index + 1 < len(starts) else len(course.along)
    return slice(course.starts[index], end)


def reached_top(course: Course, along: float, point: Passed) -> bool:
    """The recording must reach the mapped height at the point itself and at the top."""
    if course.altitudes is None or point.away > NEAR_M or abs(along - point.along) > ON_IT:
        return False
    if point.height is None and "mountain" in point.kinds:
        return False
    top, there = np.interp([along, point.along], course.along, course.altitudes)
    levels = [top, there] if point.height is None else [top, there, point.height]
    return bool(np.ptp(levels) <= _THE_SAME)


def fallback_climbs(
    course: Course,
    passed: Sequence[Passed],
    mapped: Sequence[Climb] = (),
    *,
    detected: Sequence[Climb] | None = None,
) -> list[Climb]:
    """Keep the map's matches and use bundled names for climbs the map missed."""
    if detected is None:
        detected = detected_climbs(course)
    unmatched = [rise for rise in detected if not any(_overlap(rise, hit) for hit in mapped)]
    known = named_climbs(course, passed, detected=unmatched)
    return sorted([*mapped, *known], key=lambda climb: climb.since)


def named_climbs(
    course: Course, passed: Sequence[Passed], *, detected: Sequence[Climb] | None = None
) -> list[Climb]:
    """Each climb with the name of where it ends: of the pass or hill there, else of the mountain.
    The nearest one wins, and none when two are about as near."""
    heights = course.altitudes
    if heights is None:
        return []
    found = []
    for each in passed:
        piece = piece_at(course, each.along)
        candidate = _climb(course.along[piece], heights[piece], each)
        if candidate and detected is not None:
            candidate = _on_ascent(course, detected, candidate, each)
        if candidate:
            found.append((each, candidate))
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


def _on_ascent(
    course: Course, detected: Sequence[Climb], climb: Climb, point: Passed
) -> Climb | None:
    if "resort" in point.kinds or point.away > ON_IT:
        return None
    matches = [rise for rise in detected if _overlap(rise, climb)]
    if len(matches) != 1:
        return None
    [rise] = matches
    if point.kinds & {"mountain", "pass"} and not reached_top(course, rise.until, point):
        return None
    top = point.height if climb.kind == "mountain" and point.height is not None else rise.top
    return rise._replace(name=point.name, links=point.links, kind=climb.kind, top=top)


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
    climb = _measured(along, heights, parts)
    kind = next((kind for kind in ("pass", "mountain") if kind in to.kinds), "")
    return climb._replace(name=to.name, links=to.links, kind=kind) if climb else None


def _measured(
    along: np.ndarray, heights: np.ndarray, parts: tuple[float, float] | None
) -> Climb | None:
    if parts is None:
        return None
    low, high = np.interp(parts, along, heights)
    if high - low < max(_LEAST_M, _CLIMBS * (parts[1] - parts[0])):
        return None
    return Climb("", *parts, float(high - low), float(high))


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
    return _ascent(along, heights, int(highest))


def _ascent(along: np.ndarray, heights: np.ndarray, highest: int) -> tuple[float, float] | None:
    parts = _from(along, heights, 0, highest)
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
