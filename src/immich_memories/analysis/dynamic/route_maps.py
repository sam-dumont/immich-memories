"""The routes of a film as units: a day's recording on a map, with pictures taken along it.

Which outings are worth a map was settled before (`tracks.matching`). A journey and an event lead
their film: as many days as it has time for, the event with more pictures. A holiday gets one map,
of the outing that stood out. A map takes photos of the film that
follow each other and were taken on the route, and adds extra pictures of it that passed the
film's checks. A day whose photos all have to stay shots can still have a map of extra ones,
right beside them. A day without any picture on its route gets no map.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time
from itertools import accumulate, chain
from operator import itemgetter
from random import Random
from typing import Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Machine, runs_on
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.units import AFTER, BEFORE, GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import SCENERY, ExtraPicture
from immich_memories.route_map.chooser import (
    Screen,
    best_part,
    extras_to_add,
    looks_of,
    rows_on_the_route,
)
from immich_memories.route_map.colours import PALETTE
from immich_memories.route_map.scene import Look
from immich_memories.tracks.library import track_library
from immich_memories.tracks.outings import Special
from immich_memories.tracks.pictures import PlacedBy, RoutePicture, most_telling_first
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay
from immich_memories.tracks.saved_routes import load_film_routes

ROUTE_MAP = "route-map"
ROUTE_MAP_TILTED = "route-map-tilted"

# Beats of 0.6 seconds, at least and at ease. The route is there to read before the first
# picture comes in, a picture stands still for two seconds or more, and the whole route closes.
_OPENS = (4, 5)
_EACH = (6, 8)
_CLOSES = (5, 6)
# An event is told by its pictures. A day of a journey is one of several, and an outing of a
# holiday is not what the film is about.
_MOST_OF_AN_EVENT = 5
_MOST = 3
# One extra picture beside shots that stay where they are is no reason for a map.
_LEAST_ON_THEIR_OWN = 2
# What makes one day of a journey its special one. Somewhere new is where every day of it goes.
_STANDS_OUT = frozenset(Special) - {Special.NEW_PLACE, Special.MOVED_ON}
# Named for each day to the film's search for extra pictures.
_MOST_NAMED = 40


def route_maps(film: FilmContext) -> RouteMaps | None:
    """The maker for one film; None when it has no route worth a map."""
    routes = load_film_routes(film.artifact_dir, track_library())
    if not routes.days:
        return None
    machine = film.machine() if film.machine else Machine.GPU
    return RouteMaps(routes, tilts=runs_on(ROUTE_MAP_TILTED, machine))


@dataclass(frozen=True)
class RouteMaps:
    """Makes a group for every day of the film's routes that has something to show on it."""

    routes: FilmRoutes
    # Whether the machine this film is made for has the power for the tilted map.
    tilts: bool = True

    @property
    def switch(self) -> str | None:
        return None

    @property
    def extra_pictures(self) -> tuple[str, ...] | None:
        """The pictures along the routes that the film left out, the most telling first."""
        named = tuple(
            picture.asset_id
            for day in self.routes.days
            for picture in most_telling_first(day.others)[:_MOST_NAMED]
        )
        return named or None

    def units(self, cut: SettledCut) -> Iterable[Unit]:
        days = self.routes.days
        looks = looks_of(days, cut.seed, tilts=self.tilts)
        colour = Random(cut.seed).randrange(len(PALETTE))  # noqa: S311
        found = {place: list(self._units(day, cut)) for place, day in enumerate(days)}
        found = {place: units for place, units in found.items() if units}
        if not found:
            return
        last = max(found)
        journey = is_journey(self.routes)
        for place in self._in_turn(found, cut):
            options: dict[str, Any] = {
                "day": days[place].day.isoformat(),
                "look": str(looks[place]),
                "colour": colour,
                "closes": journey and place == last,
            }
            effect = ROUTE_MAP_TILTED if looks[place] is Look.FOLLOW else ROUTE_MAP
            yield from (replace(unit, effect=effect, options=options) for unit in found[place])

    def _in_turn(self, found: Mapping[int, Sequence[Unit]], cut: SettledCut) -> list[int]:
        """The days that get a map, the one that matters most to the film first."""
        days = self.routes.days
        if is_journey(self.routes):
            return _of_a_journey(found, days, cut)
        if self.routes.role is Role.CENTRE:
            return sorted(found, key=lambda place: days[place].event is None)
        return _outings(found, days)

    def _units(self, day: RouteDay, cut: SettledCut) -> Iterable[Unit]:
        """The day's map with all its pictures, then with fewer for a film short of time."""
        placed = _with_a_place(day)
        extras = [
            _Extra(placed[extra.asset_id], extra)
            for extra in cut.material.extras
            if extra.asset_id in placed.keys() - cut.taken
        ]
        journey = is_journey(self.routes)
        most = _MOST_OF_AN_EVENT if day.event else _MOST
        part = best_part(_rows(cut, placed), most)
        if not part:
            yield from _beside_the_shots(cut, placed, extras, most)
            return
        shown = _pictures(part)
        span = _dates_around(cut, shown[0].asset_id, shown[-1].asset_id)
        # A journey spends its time on more days, not on more pictures of one.
        room = 0 if journey else most - len(shown)
        added = _extras_between(span, extras, shown, room)
        for count in range(len(added), 0, -1):
            yield _group(shown, added[:count])
        # Whole screens only: half of a shared one can't move.
        for count in range(len(part), 0, -1):
            yield _group(_pictures(part[:count]), [])


@dataclass(frozen=True)
class _Extra:
    """A picture of the route the film left out, and what its checks said of it."""

    picture: RoutePicture
    vetted: ExtraPicture

    @property
    def taken(self) -> datetime:
        """When it was taken, on the clock of where it was taken, as the film's shots are dated.

        One tied to the route by its place says so by the route: its own time is the one a
        photographer's export gave it.
        """
        by_time = self.picture.placed_by in {PlacedBy.TIME, PlacedBy.TIME_AND_PLACE}
        moment = self.picture.taken if by_time else self.picture.at
        clock = self.vetted.taken.tzinfo or UTC
        return datetime.fromtimestamp(moment, clock).replace(tzinfo=None)


def _outings(found: Mapping[int, Sequence[Unit]], days: Sequence[RouteDay]) -> list[int]:
    """The events of a film whose centre is something else, or its one outing with most to show."""
    if events := [place for place in found if days[place].event is not None]:
        return events
    return [
        max(
            found,
            key=lambda place: (_stands_out(days[place]), len(found[place][0].pictures), -place),
        )
    ]


def _stands_out(day: RouteDay) -> int:
    """In how many ways this day was a special one."""
    return len(_STANDS_OUT.intersection(day.special))


def _of_a_journey(
    found: Mapping[int, Sequence[Unit]], days: Sequence[RouteDay], cut: SettledCut
) -> list[int]:
    """The days in the order they get their time: the last one, which ends on the whole
    journey, the first, then the most special. Between equals, the one whose map costs the film
    least comes first, then the one farthest from the others."""
    costs = {place: _seconds_it_costs(units[0], cut) for place, units in found.items()}
    order = list(dict.fromkeys((max(found), min(found))))
    while left := found.keys() - set(order):
        order.append(
            min(
                left,
                key=lambda place: (
                    -_stands_out(days[place]),
                    costs[place],
                    -min(abs(place - other) for other in order),
                    place,
                ),
            )
        )
    return order


def _seconds_it_costs(unit: Unit, cut: SettledCut) -> int:
    """What the map needs past the time its photos had, in whole seconds."""
    freed = cut.freed_seconds(unit.chosen) if unit.chosen else 0.0
    return round(unit.needs[0].least * cut.beat_seconds - freed)


def _with_a_place(day: RouteDay) -> dict[str, RoutePicture]:
    """The day's pictures that stand on its line, not in a hole of the recording."""
    pictures = (*day.pictures, *day.others)
    return {picture.asset_id: picture for picture in pictures if day.place_of(picture) is not None}


def _rows(cut: SettledCut, placed: Mapping[str, RoutePicture]) -> list[list[Screen]]:
    free = {shot.asset_id for shot in cut.shots if _may_move(shot)} - cut.taken
    parts = (rows_on_the_route(screens, placed, free) for screens in _between_cards(cut))
    return list(chain.from_iterable(parts))


def _pictures(screens: Iterable[Screen]) -> list[RoutePicture]:
    return list(chain.from_iterable(screens))


def _extras_between(
    span: tuple[datetime, datetime],
    extras: Iterable[_Extra],
    shown: Sequence[RoutePicture],
    room: int,
) -> list[_Extra]:
    """The vetted extra pictures from these dates that say most, one of empty scenery at most."""
    offered = {row.picture.asset_id: row for row in extras if span[0] <= row.taken <= span[1]}
    added = extras_to_add(shown, [row.picture for row in offered.values()], room)
    return _one_scenery([offered[picture.asset_id] for picture in added])


def is_journey(routes: FilmRoutes) -> bool:
    """Whether the film's maps are the days of one journey, told as such."""
    return (
        routes.role is Role.CENTRE
        and len(routes.days) > 1
        and not any(day.event for day in routes.days)
    )


def _may_move(shot: CutShot) -> bool:
    return not (shot.moving or shot.favourite) and shot.taken_at is not None


def _between_cards(cut: SettledCut) -> list[list[tuple[str, ...]]]:
    """The film's screens, in parts without a card inside."""
    parts: list[list[tuple[str, ...]]] = [[]]
    for screen in cut.screens():
        if screen[0].card is not None:
            parts.append([])
        parts[-1].append(tuple(shot.asset_id for shot in screen))
    return parts


def _dates_around(cut: SettledCut, first: str, last: str) -> tuple[datetime, datetime]:
    """The dates an extra picture may have between these shots, on their side of any card."""
    names = [shot.asset_id for shot in cut.shots]
    start, end = names.index(first), names.index(last)
    earliest = _date(cut.shots[start])
    if not start:
        earliest = datetime.combine(earliest, time.min)
    elif cut.shots[start].card is None:
        earliest = _date(cut.shots[start - 1])
    return earliest, _until(cut, end)


def _until(cut: SettledCut, place: int) -> datetime:
    """Up to when the film is still at this shot."""
    if place + 1 == len(cut.shots):
        return datetime.combine(_date(cut.shots[place]), time.max)
    following = cut.shots[place + 1]
    return _date(cut.shots[place] if following.card else following)


def _date(shot: CutShot) -> datetime:
    # A film sorts by date, so a neighbour without one leaves nothing to add beside it.
    return shot.taken_at or datetime.max


def _one_scenery(added: Sequence[_Extra]) -> list[_Extra]:
    """A group shows one picture without anybody the film is about, no more."""
    empty = accumulate(row.vetted.who == SCENERY for row in added)
    return [
        row
        for row, count in zip(added, empty, strict=True)
        if count <= 1 or row.vetted.who != SCENERY
    ]


def _beside_the_shots(
    cut: SettledCut, placed: Mapping[str, RoutePicture], extras: Sequence[_Extra], most: int
) -> Iterable[Unit]:
    """A map of extra pictures before or after one of the day's shots, which all stay."""
    choices = []
    for screen in cut.screens():
        first, last = screen[0], screen[-1]
        if first.taken_at is None or last.taken_at is None or last.asset_id not in placed:
            continue
        until, following = first.taken_at, _until(cut, cut.shots.index(last))
        since = _dates_around(cut, first.asset_id, first.asset_id)[0]
        for at, anchor, span in (
            (AFTER, last, (last.taken_at, following)),
            (BEFORE, first, (since, until)),
        ):
            added = _extras_between(span, extras, (), most)
            if len(added) >= _LEAST_ON_THEIR_OWN:
                choices.append((len(added), at, anchor.asset_id, added))
    if choices:
        _, at, anchor_id, added = max(choices, key=itemgetter(0))
        for count in range(len(added), _LEAST_ON_THEIR_OWN - 1, -1):
            yield replace(_group([], added[:count]), at=at, anchor=anchor_id)


def _group(shown: Sequence[RoutePicture], added: Sequence[_Extra]) -> Unit:
    along = sorted(
        [(picture.at, 0, picture, None) for picture in shown]
        + [(row.picture.at, 1, row.picture, row.taken.isoformat()) for row in added],
        key=itemgetter(0, 1),
    )
    pictures = tuple(
        Picture(
            picture.asset_id,
            "extra" if extra else "chosen",
            enters=float(_OPENS[1] + _EACH[1] * number),
            taken_at=taken,
        )
        for number, (_, extra, picture, taken) in enumerate(along)
    )
    needs = tuple(
        Need(
            count,
            *(float(o + count * e + c) for o, e, c in zip(_OPENS, _EACH, _CLOSES, strict=True)),
        )
        for count in range(len(pictures), 0, -1)
    )
    leaves = float(_OPENS[1] + _EACH[1] * len(pictures))
    return Unit(GROUP, pictures, ROUTE_MAP, needs=needs, leaves=leaves)
