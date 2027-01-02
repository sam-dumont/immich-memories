"""On skis the top is a place, even when the way there was a lift."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np

from immich_memories.i18n import film_text
from immich_memories.route_map.climb_names import reached_peak
from immich_memories.route_map.climbs import reached_top
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.roads import local_name
from immich_memories.route_map.totals import height_text
from immich_memories.tracks.climbing import heights_jump


def _inside(course: Course, plane: Plane, way: dict[str, Any]) -> float | None:
    points = way.get("geometry", [])
    if len(points) < 4 or points[0] != points[-1]:
        return None
    xy = plane.metres(
        np.array([point["lat"] for point in points]), np.array([point["lon"] for point in points])
    )
    polygon = np.column_stack(xy).astype(np.float32)
    within = np.array(
        [
            cv2.pointPolygonTest(polygon, (float(x), float(y)), False) >= 0
            for x, y in zip(course.x, course.y, strict=True)
        ]
    )
    if within.mean() <= 0.5:
        return None
    return float(course.along[np.argmax(within)])


def _resorts(
    course: Course, plane: Plane, elements: Sequence[dict[str, Any]], locale: str
) -> dict[str, Passed]:
    found = {}
    for way in elements:
        tags = way.get("tags", {})
        if tags.get("landuse") != "winter_sports" or not (name := local_name(tags, locale)):
            continue
        if (along := _inside(course, plane, way)) is not None:
            found[name] = Passed(frozenset({"resort"}), name, along, None)
    return found


def ski_stops(
    course: Course,
    plane: Plane,
    passed: Sequence[Passed],
    elements: Sequence[dict[str, Any]],
    locale: str,
) -> list[Passed]:
    """One area the skier was in, and how high they came. No lift name or climbing time."""
    areas = _resorts(course, plane, elements, locale)
    if not areas and not any(
        way.get("tags", {}).get("landuse") == "winter_sports" and way.get("geometry")
        for way in elements
    ):
        areas = {point.name: point for point in reversed(passed) if "resort" in point.kinds}
    stops = list(areas.values()) if len(areas) == 1 else []
    if course.altitudes is None:
        return stops
    high = int(np.argmax(course.altitudes))
    height = float(course.altitudes[high])
    peak = reached_peak(course, plane, elements, locale)
    if peak is None:
        peak = _offline_top(course, float(course.along[high]), passed)
    if peak and peak.height is not None:
        stops.append(peak._replace(name=f"{peak.name} ({height_text(peak.height, locale)})"))
    elif not heights_jump(course.altitudes, course.along):
        name = film_text("figure.highest", locale, height=height_text(round(height), locale))
        stops.append(Passed(frozenset(), name, float(course.along[high]), height))
    return stops


def _offline_top(course: Course, along: float, passed: Sequence[Passed]) -> Passed | None:
    peaks = {
        point.name: point
        for point in passed
        if "mountain" in point.kinds and reached_top(course, along, point, passed)
    }
    return next(iter(peaks.values())) if len(peaks) == 1 else None
