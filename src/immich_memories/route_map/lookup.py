"""What the recording gives us reason to ask a map about, by whole square."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.named_ways import ON_IT
from immich_memories.route_map.roads import MOST_SQUARES, answer_kept, boxes, squares_of
from immich_memories.route_map.surfaces import WORDS
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily

Square = tuple[int, int]
_PEAK = 'node["natural"="peak"]["name"]'
_TOP = ('node["mountain_pass"="yes"]["name"]', 'node["natural"="saddle"]["name"]', _PEAK)
# A parallel, unnamed road must be able to rule a named one out.
_WAYS = 'way["highway"]'
_RESORT = 'nwr["landuse"="winter_sports"]["name"]'
_STONES = "|".join(tag for tag, word in WORDS.items() if word == "cobbles")
_SECTORS = f'way["highway"]["surface"~"^({_STONES})$"]'


def questions(
    line: Line, course: Course, sport: SportFamily, climbs: Sequence[Climb], cobbles: Sequence[Mark]
) -> dict[Square, set[str]]:
    """Ask about tops only at the end of a rise, roads only on the way up."""
    wanted: dict[Square, set[str]] = defaultdict(set)
    if sport is SportFamily.SKI:
        for square in squares_of(line):
            wanted[square].update((_PEAK, _RESORT))
        return wanted
    at = np.interp(line.times, course.times, course.along)
    for mark in cobbles:
        for square in squares_of(line.part((at >= mark.since) & (at <= mark.until))):
            wanted[square].add(_SECTORS)
    for climb in climbs:
        for square in squares_of(line.part((at >= climb.since) & (at <= climb.until))):
            wanted[square].add(_WAYS)
        for square in squares_of(line.part(np.abs(at - climb.until) <= ON_IT)):
            wanted[square].update(_TOP)
    return wanted


def mapped_features(
    address: str, folder: Path, wanted: dict[Square, set[str]]
) -> list[dict[str, Any]]:
    """One bounded lookup through the same cache and refusal policy as road surfaces."""
    if not address or not wanted or len(wanted) > MOST_SQUARES:
        return []
    order = sorted(wanted)
    parts = (
        f"{tag}{box};"
        for key, box in zip(order, boxes(order), strict=True)
        for tag in sorted(wanted[key])
    )
    return answer_kept(
        address, "(" + "".join(parts) + ");", folder, _usable, "No map names for this route: %s"
    )


def _usable(elements: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reject malformed map answers inside the cache's error boundary."""
    for item in elements:
        if not isinstance(item, dict) or not isinstance(tags := item.get("tags", {}), dict):
            raise ValueError
        if not all(isinstance(value, str) for value in tags.values()):
            raise ValueError
        points = [item] if item["type"] == "node" else item.get("geometry", [])
        for pt in points:
            if not (-90 <= pt["lat"] <= 90 and -180 <= pt["lon"] <= 180):
                raise ValueError
    return list(elements)
