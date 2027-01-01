"""Names for the climbs already found in a recording, from local OpenStreetMap results."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

import numpy as np

from immich_memories.route_map.climbs import Climb, piece_at, reached_top, top_height
from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import ON_IT, Passed
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.roads import local_name
from immich_memories.route_map.stretches import EVERY_M, NEAR_M, surfaces_under
from immich_memories.route_map.town import STREETS
from immich_memories.tracks.line import Floats

__all__ = ["matched_climbs", "reached_peak"]


def reached_peak(
    course: Course,
    plane: Plane,
    elements: Sequence[dict[str, Any]],
    locale: str,
) -> Passed | None:
    """A summit reached on skis is a high point even when the way up was a lift."""
    if course.altitudes is None:
        return None
    along = float(course.along[np.argmax(course.altitudes)])
    nodes = [node for node in elements if node.get("type") == "node"]
    return _at_top(course, plane, along, nodes, locale, peaks_only=True)


def matched_climbs(
    course: Course,
    plane: Plane,
    detected: Sequence[Climb],
    elements: Sequence[dict[str, Any]],
    locale: str,
) -> list[Climb]:
    """Prefer a pass, then a summit. Otherwise give the road that carried most of the climb."""
    nodes = [element for element in elements if element.get("type") == "node"]
    named = []
    along = np.arange(0, course.length, EVERY_M)
    under = None
    for climb in detected:
        top = _at_top(course, plane, climb.until, nodes, locale)
        if top:
            height = top_height(top, climb.top)
            named.append(climb._replace(name=top.name, kind=next(iter(top.kinds)), top=height))
            continue
        if under is None:
            streets, labels = _streets(plane, elements, locale)
            under = surfaces_under(*course.at(along), streets, unambiguous=True)
        segment = under[(along >= climb.since) & (along < climb.until)]
        for name, count in Counter(segment).items():
            # The last matching sample can lie just beyond a junction.
            covered = (count - 1) * EVERY_M - NEAR_M
            if name and covered > (climb.until - climb.since) / 2:
                named.append(climb._replace(name=labels.get(name, name), kind="road"))
    return named


def _streets(
    plane: Plane, elements: Sequence[dict[str, Any]], locale: str
) -> tuple[list[tuple[str, Floats, Floats]], dict[str, str]]:
    streets = []
    labels = {}
    for way in elements:
        tags = way.get("tags", {})
        if way.get("type") != "way" or "highway" not in tags:
            continue
        points = way.get("geometry", [])
        if len(points) < 2 or not all(points):
            continue
        # A closer path or unnamed road rules out a name on the road beside it.
        name = tags.get("name", "") if tags["highway"] in STREETS else ""
        if name and (label := local_name(tags, locale)) != name:
            labels[name] = label
        lat = np.array([point["lat"] for point in points])
        lon = np.array([point["lon"] for point in points])
        streets.append((name, *plane.metres(lat, lon)))
    return streets, labels


def _at_top(
    course: Course,
    plane: Plane,
    along: float,
    nodes: Sequence[dict[str, Any]],
    locale: str,
    *,
    peaks_only: bool = False,
) -> Passed | None:
    if course.altitudes is None:
        return None
    points = _positions(course, plane, along, nodes, locale)
    found = [point for point in points if reached_top(course, along, point, points)]
    if peaks_only:
        preferred = [spot for spot in found if "mountain" in spot.kinds]
    else:
        preferred = [spot for spot in found if "pass" in spot.kinds] or found
    if len({spot.name for spot in preferred}) != 1:
        return None
    return min(preferred, key=lambda spot: spot.away)


def _positions(
    course: Course,
    plane: Plane,
    along: float,
    nodes: Sequence[dict[str, Any]],
    locale: str,
) -> list[Passed]:
    # The sensor's highest reading can be a little before or after a pass.
    section = piece_at(course, along)
    piece = course.along[section]
    since = max(piece[0], along - ON_IT)
    until = min(piece[-1], along + ON_IT)
    at = np.unique(np.append(np.arange(since, until, EVERY_M), [along, until]))
    x, y = course.at(at)
    points = []
    for node in nodes:
        spot = _spot(node, locale)
        if spot is None:
            continue
        px, py = plane.metres(np.asarray(node["lat"]), np.asarray(node["lon"]))
        distances = np.hypot(x - px, y - py)
        closest = int(np.argmin(distances))
        away = float(distances[closest])
        if away <= ON_IT:
            points.append(spot._replace(along=float(at[closest]), away=away))
        elif spot.height is not None:
            # A distant pass on this same piece can help check the altimeter.
            distances = np.hypot(course.x[section] - px, course.y[section] - py)
            i = int(np.argmin(distances))
            if distances[i] <= NEAR_M:
                points.append(spot._replace(along=float(piece[i]), away=float(distances[i])))
    return points


def _spot(node: dict[str, Any], locale: str) -> Passed | None:
    tags = node.get("tags", {})
    name = local_name(tags, locale)
    if not name or "lat" not in node or "lon" not in node:
        return None
    if tags.get("mountain_pass") == "yes" or tags.get("natural") == "saddle":
        kind = "pass"
    elif tags.get("natural") == "peak":
        kind = "mountain"
    else:
        return None
    try:
        height = float(tags["ele"]) if "ele" in tags else None
    except (ValueError, TypeError):
        return None
    return Passed(frozenset({kind}), name, 0.0, height)
