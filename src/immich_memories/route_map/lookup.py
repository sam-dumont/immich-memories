"""What the recording gives us reason to ask a map about, by whole square."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from math import ceil, floor
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.route_map.climbs import Climb
from immich_memories.route_map.course import Course
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.named_ways import ON_IT
from immich_memories.route_map.roads import (
    MOST_SQUARES,
    answer_file,
    answer_kept,
    boxes,
    hold_large_group,
    keep_elements,
    squares_of,
)
from immich_memories.route_map.surfaces import WORDS
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily

Square = tuple[int, int]
Wants = dict[Square, set[str]]
_UNSAID = "No map names for this route: %s"
_PEAK = 'node["natural"="peak"]["name"]'
_CROSSING = 'node["mountain_pass"="yes"]["name"]'
_SADDLE = 'node["natural"="saddle"]["name"]'
_TOP = (_CROSSING, _SADDLE, _PEAK)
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


def cache_features(address: str, folder: Path, days: Sequence[Wants]) -> None:
    """Ask once for a film's missing days where they fit, without adding any squares or tags."""
    if not address:
        return
    pending: dict[Path, Wants] = {}
    together: Wants = defaultdict(set)
    for wanted in days:
        if not wanted or len(wanted) > MOST_SQUARES:
            continue
        file = answer_file(address, _question(wanted), folder)
        if file.is_file():
            continue
        if len(together.keys() | wanted.keys()) > MOST_SQUARES:
            if not _ask_together(address, folder, together, pending):
                return
            together.clear()
            pending.clear()
        pending[file] = wanted
        for square, tags in wanted.items():
            together[square].update(tags)
    if pending:
        _ask_together(address, folder, together, pending)


def _ask_together(address: str, folder: Path, together: Wants, pending: dict[Path, Wants]) -> bool:
    # A successful reply with no features is an answer. A refusal must leave every day open.
    question = _question(together)
    replies = answer_kept(address, question, folder, lambda rows: [_usable(rows)], _UNSAID)
    if not replies:
        return hold_large_group(
            address, question, folder, [_question(day) for day in pending.values()]
        )
    combined = answer_file(address, question, folder)
    for file, wanted in pending.items():
        if file != combined:
            keep_elements(file, [item for item in replies[0] if _requested(item, wanted)])
    return True


def _requested(item: dict[str, Any], wanted: Wants) -> bool:
    tags = item.get("tags", {})
    filters = set()
    if tags.get("landuse") == "winter_sports" and "name" in tags:
        filters.add(_RESORT)
    if item["type"] == "way" and "highway" in tags:
        filters.add(_WAYS)
        if WORDS.get(tags.get("surface")) == "cobbles":
            filters.add(_SECTORS)
    if item["type"] == "node" and "name" in tags:
        if tags.get("natural") == "peak":
            filters.add(_PEAK)
        if tags.get("mountain_pass") == "yes":
            filters.add(_CROSSING)
        if tags.get("natural") == "saddle":
            filters.add(_SADDLE)
    return any(not filters.isdisjoint(wanted.get(key, ())) for key in _squares(item))


def _points(item: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if item["type"] == "node":
        yield item
    yield from item.get("geometry", ())
    for member in item.get("members", ()):
        if not isinstance(member, dict):
            raise ValueError
        if member.get("type") == "node":
            yield member
        yield from member.get("geometry", ())


def _squares(item: dict[str, Any]) -> Iterator[Square]:
    # Overpass includes the bounding edge on both sides of a square.
    for point in _points(item):
        y, x = point["lat"] * 10, point["lon"] * 10
        for i in {floor(y), ceil(y) - 1}:
            for j in {floor(x), ceil(x) - 1}:
                yield i, j


def mapped_features(address: str, folder: Path, wanted: Wants) -> list[dict[str, Any]]:
    """One bounded lookup through the same cache and refusal policy as road surfaces."""
    if not address or not wanted or len(wanted) > MOST_SQUARES:
        return []
    return answer_kept(address, _question(wanted), folder, _usable, _UNSAID)


def _question(wanted: Wants) -> str:
    order = sorted(wanted)
    parts = (
        f"{tag}{box};"
        for key, box in zip(order, boxes(order), strict=True)
        for tag in sorted(wanted[key])
    )
    return "(" + "".join(parts) + ");"


def _usable(elements: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reject malformed map answers inside the cache's error boundary."""
    for item in elements:
        if not isinstance(item, dict) or not isinstance(tags := item.get("tags", {}), dict):
            raise ValueError
        if not all(isinstance(value, str) for value in tags.values()):
            raise ValueError
        for pt in _points(item):
            if not (-90 <= pt["lat"] <= 90 and -180 <= pt["lon"] <= 180):
                raise ValueError
    return list(elements)
