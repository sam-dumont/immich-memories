"""Names for stretches already proved to be cobbled."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, NamedTuple

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.named_ways import Passed, sectors_on
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.roads import local_name, roads
from immich_memories.route_map.stretches import EVERY_M, NEAR_M, stretches, surfaces_under
from immich_memories.route_map.surfaces import WORDS
from immich_memories.route_map.totals import Ground
from immich_memories.route_map.town import STREETS
from immich_memories.tracks.line import Floats

_Street = tuple[str, Floats, Floats]


class _Names(NamedTuple):
    sector: str
    explicit: bool
    local: str = ""
    aliases: tuple[str, ...] = ()


def _same(short: str, long: str) -> bool:
    # Shipped names drop class prefixes. Match only a complete name at a word boundary.
    words = re.findall(r"\w+", short.casefold())
    return bool(words) and re.findall(r"\w+", long.casefold())[-len(words) :] == words


def named_sectors(
    course: Course,
    plane: Plane,
    grounds: Sequence[Ground],
    passed: list[Passed],
    elements: list[dict[str, Any]],
    locale: str,
) -> list[Passed]:
    """Name cobbles where the recording follows a sector in either direction."""
    stones = [mark for ground in grounds if ground.word == "cobbles" for mark in ground.marks]
    if not stones:
        return []
    labels, streets = _streets(plane, elements, locale)
    # If the server located this very sector we must follow its geometry. A point
    # at a crossing cannot revive a sector the rider only went past.
    mapped = {
        name for label in labels.values() for name in (label.sector, label.local, *label.aliases)
    }
    sectors = []
    known = sectors_on(passed)
    other = [mark for ground in grounds if ground.word != "cobbles" for mark in ground.marks]
    for mark in stones:
        if any(part.until > mark.since and part.since < mark.until for part in other):
            continue
        here = [each for each in known if mark.since <= each.along <= mark.until]
        fallback = [
            each
            for each in here
            if each.away <= NEAR_M and not any(_same(each.name, label) for label in mapped)
        ]
        sectors.extend(_along(course, mark, streets, labels, here, fallback))
    return sorted(sectors, key=lambda each: each.along)


def _streets(
    plane: Plane, elements: list[dict[str, Any]], locale: str
) -> tuple[dict[str, _Names], list[_Street]]:
    # Keep unnamed streets too. They can be closer than the one with a name.
    keys = {_Names("", False): ""}
    streets = []
    for element in elements:
        tags = element.get("tags", {})
        if not tags.get("highway") or WORDS.get(tags.get("surface")) != "cobbles":
            continue
        if element.get("type") != "way" or not all(element.get("geometry", ())):
            continue
        for road in roads([element]):
            key = keys.setdefault(_names(tags, locale), str(len(keys)))
            streets.append((key, *plane.metres(road.latitudes, road.longitudes)))

    return {key: label for label, key in keys.items()}, streets


def _aliases(tags: dict[str, str]) -> tuple[str, ...]:
    return tuple(
        text.strip()
        for key in ("alt_name", "loc_name")
        for text in tags.get(key, "").split(";")
        if text.strip()
    )


def _names(tags: dict[str, str], locale: str) -> _Names:
    if tags["highway"] in STREETS or tags["highway"] == "track":
        for key in ("name:cobbles", "alt_name", "loc_name"):
            label = local_name(tags, locale, key).partition(";")[0].strip()
            if label:
                local = tags.get(key, "").partition(";")[0].strip()
                explicit = key == "name:cobbles"
                return _Names(label, explicit, local or label, () if explicit else _aliases(tags))
    return _Names("", False)


def _matching(label: _Names, here: list[Passed]) -> _Names:
    """Group variants by an independently known sector, never by a translated street alone."""
    for point in here:
        if _same(point.name, label.local):
            display = label.sector if label.sector != label.local else point.name
            return _Names(display, label.explicit, point.name)
        if any(_same(point.name, alias) for alias in label.aliases):
            return _Names(point.name, False, point.name)
    return label


def _along(
    course: Course,
    mark: Mark,
    streets: list[_Street],
    labels: dict[str, _Names],
    here: list[Passed],
    fallback: list[Passed],
) -> list[Passed]:
    at = np.arange(mark.since, mark.until, EVERY_M)
    under = surfaces_under(*course.at(at), streets, unambiguous=True)
    agreed = {key: _matching(label, here) for key, label in labels.items()}
    names = [agreed[key] for key in under]
    if not any(label.local for label in names):
        return fallback
    found = []
    for local, first, after in stretches(np.array([label.local for label in names], object)):
        following = {label for label in names[first:after] if label.local == local}
        translations = {label.sector for label in following} - {local}
        name = next(iter(translations)) if len(translations) == 1 else local
        start = float(at[first])
        metres = round((after - first) * EVERY_M)
        end = min(start + metres, mark.until)
        along = (start + end) / 2
        point = next(
            (
                each
                for each in here
                if start <= each.along <= start + metres
                and (_same(each.name, local) or _same(each.name, name))
            ),
            None,
        )
        if point:
            found.append(
                point._replace(
                    name=name if translations else point.name,
                    along=along,
                    metres=point.metres or metres,
                    span=(start, end),
                )
            )
        # Multiple streets can share a local alias without being a race sector.
        elif any(label.explicit for label in following):
            found.append(
                Passed(frozenset({"cobbles"}), name, along, None, metres=metres, span=(start, end))
            )
    return found
