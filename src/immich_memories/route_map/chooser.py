"""Which pictures stand on a route map, and how each day of a film is drawn."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import chain
from random import Random

import numpy as np

from immich_memories.route_map.scene import Look
from immich_memories.tracks.events import EventShot
from immich_memories.tracks.pictures import RoutePicture, most_telling_first
from immich_memories.tracks.routes import RouteDay

# Fewer metres between the lowest and the highest point, and the climbs say nothing.
_REAL_CLIMB_M = 120.0
# Nearer to each other than this share of the route, two pictures stand on one place.
_SAME_PLACE = 0.03
_PARTS = {
    EventShot.START: "before",
    EventShot.START_NUMBER: "before",
    EventShot.FINISH: "after",
    EventShot.MEDAL: "after",
}

# What is on screen at once: one shot, or the ones that share a screen.
Screen = tuple[RoutePicture, ...]


def rows_on_the_route(
    screens: Iterable[Sequence[str]], placed: Mapping[str, RoutePicture], free: Collection[str]
) -> list[list[Screen]]:
    """The film's screens in a row that can stand on the route together, in the film's order.

    One that isn't free to move, or would take the route backwards, ends the row.
    """
    rows: list[list[Screen]] = [[]]
    for screen in screens:
        if not all(key in placed and key in free for key in screen):
            rows.append([])
            continue
        pictures = tuple(placed[key] for key in screen)
        if not _goes_on(pictures):
            rows.append([])
            continue
        if rows[-1] and not _goes_on((rows[-1][-1][-1], *pictures)):
            rows.append([])
        rows[-1].append(pictures)
    return [row for row in rows if row]


def _goes_on(pictures: Sequence[RoutePicture]) -> bool:
    moments = [picture.at for picture in pictures]
    return moments == sorted(moments)


def best_part(rows: Iterable[list[Screen]], most: int) -> list[Screen]:
    """The screens in a row that say most of the day, with at most `most` pictures.

    What only an event has goes first, then more pictures, then more of the way.
    """
    parts = [
        row[start:end]
        for row in rows
        for start in range(len(row))
        for end in range(start + 1, len(row) + 1)
        if sum(map(len, row[start:end])) <= most
    ]
    return max(parts, key=_worth, default=[])


def _worth(part: Sequence[Screen]) -> tuple[int, int, float]:
    pictures = list(chain.from_iterable(part))
    telling = sum((picture.shows is not None) + picture.with_person for picture in pictures)
    return telling, len(pictures), pictures[-1].share - pictures[0].share


def extras_to_add(
    shown: Sequence[RoutePicture], offered: Iterable[RoutePicture], room: int
) -> list[RoutePicture]:
    """More pictures of the day, the most telling first, none on the place of another.

    An event gets a picture of its start, its way and its end before a second one of any.
    Those that say no more than the others are spread out: each as far as it goes from the
    pictures already on the route.
    """
    added: list[RoutePicture] = []
    waiting = most_telling_first(offered)
    while len(added) < room:
        there = [*shown, *added]
        away = {
            picture: min((abs(picture.share - other.share) for other in there), default=1.0)
            for picture in waiting
        }
        told = {_part(other) for other in there}
        waiting = tuple(picture for picture in waiting if away[picture] > _SAME_PLACE)
        if not waiting:
            break
        # The first of the smallest: they are in the order of how much they tell.
        first = min(waiting, key=lambda row: (not row.with_person, _part(row) in told))
        alike = [picture for picture in waiting if _tells(picture) == _tells(first)]
        added.append(max(alike, key=lambda picture: away[picture]))
    return added


def _part(picture: RoutePicture) -> str:
    """Of an event: before it, on its way, or after it. Every other picture is on the way."""
    return _PARTS.get(picture.shows, "way") if picture.shows else "way"


def _tells(picture: RoutePicture) -> tuple[bool, EventShot | None]:
    course = picture.shows is EventShot.COURSE
    return picture.with_person, None if course else picture.shows


def looks_for(day: RouteDay) -> tuple[Look, ...]:
    """The ways a day can be drawn: a drawn map needs altitudes, a profile something to climb."""
    heights = [piece.line.altitudes for piece in day.pieces]
    if min(float(np.isfinite(high).mean()) for high in heights) <= 0.9:
        return (Look.MAP, Look.FOLLOW)
    low, high = min(map(np.nanmin, heights)), max(map(np.nanmax, heights))
    climbs = high - low >= _REAL_CLIMB_M
    return (Look.MAP, Look.FOLLOW, Look.PAPER, *([Look.PROFILE] if climbs else []))


def looks_of(days: Sequence[RouteDay], seed: int, *, tilts: bool = True) -> list[Look]:
    """A look for every map of a film, never the same twice in a row. The same film gets the
    same ones every time. `tilts` is off for a machine too slow for the tilted map."""
    pick = Random(seed)  # noqa: S311
    chosen: list[Look] = []
    for day in days:
        able = [look for look in looks_for(day) if tilts or look is not Look.FOLLOW]
        free = [look for look in able if look not in chosen[-1:]] or able
        new = [look for look in free if look not in chosen]
        chosen.append(pick.choice(new or free))
    return chosen
