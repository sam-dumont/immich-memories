"""Cross-check what the recording shows with the map and then the offline list."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from immich_memories.i18n import resolve_film_locale
from immich_memories.route_map.climb_names import matched_climbs
from immich_memories.route_map.climbs import (
    Climb,
    detected_climbs,
    fallback_climbs,
    reached_top,
    summit_finish,
)
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.facts import ground_folder, map_server
from immich_memories.route_map.grounds import Mark
from immich_memories.route_map.highlights import highlights_on
from immich_memories.route_map.laps import circuits_on
from immich_memories.route_map.lookup import Wants, mapped_features, questions
from immich_memories.route_map.named_ways import ON_IT, Passed, passed_on, sectors_on
from immich_memories.route_map.roads import roads
from immich_memories.route_map.sector_names import named_sectors
from immich_memories.route_map.ski import ski_stops
from immich_memories.route_map.stretches import Surfaced, Surfaces
from immich_memories.route_map.totals import Ground
from immich_memories.tracks.line import Line
from immich_memories.tracks.routes import RouteDay
from immich_memories.tracks.rules import SportFamily

if TYPE_CHECKING:
    from immich_memories.config.loader import Config


class Names(NamedTuple):
    stops: list[Passed]
    climbs: list[Climb]
    sectors: list[Passed]
    visits: Sequence[Passed] = ()

    def landmarks(self, day: RouteDay, course: Course) -> list[float]:
        """One reading stop for each confirmed climb, pass or sector, even on a return trip."""
        spots = {
            part.name: part.until
            for part in highlights_on(day, course, self.climbs)
            if part.notable
        }
        for point in (*self.visits, *self.sectors):
            spots.setdefault(point.name, point.along)
        return sorted(spots.values())


def route_stops(
    day: RouteDay, course: Course, facts: Sequence[Surfaced], *, config: Config
) -> list[float]:
    """Reserve time for the same names that drawing reads from the map cache."""
    locale = resolve_film_locale(config.title_screens.locale)
    grounds = [
        Ground(
            fact.word,
            fact.share,
            [
                Mark(course.along_at(round(a, 1)), course.along_at(round(b, 1)))
                for a, b in fact.stretches
            ],
        )
        for fact in facts[:2]
    ]
    passed = passed_on(course, [piece.line for piece in day.pieces], locale)
    elements = features_on(day, course, passed, grounds, config)
    found = names_on_route(day, course, locale, passed, grounds, elements)
    return found.landmarks(day, course)


def _visited_passes(
    course: Course, passed: Sequence[Passed], climbs: Sequence[Climb]
) -> list[Passed]:
    """A pass on the way down is a place, even when no climb ends there."""
    visits = [
        point
        for point in passed
        if "pass" in point.kinds
        and not point.rough
        and point.height is not None
        and not any(first < point.along < last for first, last in course.height_gaps)
        and reached_top(course, point.along, point, passed)
        and not any(
            point.name == climb.name or abs(point.along - climb.until) <= ON_IT for climb in climbs
        )
    ]
    # Prefer the better known name at one spot. Leave a tie unsaid.
    once: dict[str, Passed] = {}
    for point in sorted(visits, key=lambda each: (-each.links, each.away)):
        if not any(
            other.name != point.name
            and abs(other.along - point.along) <= ON_IT
            and other.links >= point.links
            for other in visits
        ):
            once.setdefault(point.name, point)
    return list(once.values())


def features_on(
    day: RouteDay,
    course: Course,
    passed: list[Passed],
    grounds: Sequence[Ground],
    config: Config | None,
) -> list[dict[str, Any]]:
    """One optional map answer, shared by all the names on this day."""
    if config is None or not (server := map_server(config)):
        return []
    wanted = feature_questions(day, course, passed, grounds)
    return mapped_features(server, ground_folder(config), wanted)


def feature_questions(
    day: RouteDay, course: Course, passed: list[Passed], grounds: Sequence[Ground]
) -> Wants:
    """The same squares and filters whether preparing a whole film or drawing one day."""
    if day.sport is SportFamily.OTHER:
        return {}
    line = Line.joined([piece.line for piece in day.pieces])
    climbs = detected_climbs(course) if day.sport is not SportFamily.SKI else []
    cobbles = [mark for ground in grounds if ground.word == "cobbles" for mark in ground.marks]
    if not cobbles:
        for sector in sectors_on(passed):
            half = max(ON_IT, sector.metres / 2)
            cobbles.append(Mark(sector.along - half, sector.along + half))
    return questions(line, course, day.sport, climbs, cobbles)


def _with_stones(
    day: RouteDay, course: Course, grounds: Sequence[Ground], elements: list[dict[str, Any]]
) -> Sequence[Ground]:
    """A saved map can predate the surface lookup. Confirm it without changing the cut."""
    if not elements or any(ground.word == "cobbles" for ground in grounds):
        return grounds
    lines = [piece.line for piece in day.pieces]
    surface = Surfaces.under(lines, day.sport, list(roads(elements)))
    return [
        *grounds,
        *(
            Ground(
                "cobbles",
                part.share,
                [Mark(course.along_at(a), course.along_at(b)) for a, b in part.stretches],
            )
            for part in surface.worth_telling()
            if part.word == "cobbles"
        ),
    ]


def names_on_route(
    day: RouteDay,
    course: Course,
    locale: str,
    passed: list[Passed],
    grounds: Sequence[Ground],
    elements: list[dict[str, Any]],
) -> Names:
    """Match positions and heights here. A server never sees them."""
    plane = Plane.around([piece.line for piece in day.pieces])
    if day.sport is SportFamily.SKI:
        return Names(ski_stops(course, plane, passed, elements, locale), [], [])
    circuits = circuits_on(course, passed)
    if day.sport is SportFamily.OTHER:
        return Names(circuits, [], [])
    detected = detected_climbs(course)
    mapped = matched_climbs(course, plane, detected, elements, locale) if elements else []
    candidates = passed
    if day.sport is not SportFamily.RIDE:
        candidates = [place for place in passed if place.kinds != {"climb"}]
    climbs = fallback_climbs(course, candidates, mapped, detected=detected)
    if day.sport is SportFamily.RIDE and (finish := summit_finish(course, detected, climbs)):
        climbs.append(finish)
    stones = _with_stones(day, course, grounds, elements)
    sectors = named_sectors(course, plane, stones, passed, elements, locale)
    return Names(circuits, climbs, sectors, _visited_passes(course, candidates, climbs))
