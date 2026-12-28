"""Where the maps of an outing stand in a film about it: between two of its shots.

The film's selection, order and groups stay what they are. A map is a `passage` between two shots
that already follow each other: the shot before goes back to the place it was taken at, the marker
rides on, the map stands still with something to read, and the next shot opens at its own place.

One of them shows the whole route with the day's totals, ridden from its start to its finish. It
stands before the first shot taken at the finish, or before the last one of the way when there is
none; the film still ends on its last picture. The others tell what is worth knowing of the way
between their two shots (`route_map.stretches`), the most first, while there is time, and never
the same thing twice. Where nothing is, there is none.

Without `network.map_tiles` there is no ground to draw them on, and so no map. The film's length
gives them time (`planning.auto_duration`). A length somebody asked for gives none: they then take
what the finished cut left free. Where the place of a shot is in doubt it has no map beside it. The
plan keeps the day, the moments, what is told of them and the seed's choices, never a position: a
render reads the way again from the track files.
"""

from __future__ import annotations

import random
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Machine
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS, ROUNDING
from immich_memories.analysis.dynamic.units import PASSAGE, Need, Unit
from immich_memories.planning.auto_duration import MAPS_SHARE
from immich_memories.planning.one_event import is_one_event
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.pace import (
    MAP_SECONDS,
    SHORTEST_SECONDS,
    WHOLE_AT_LEAST_SECONDS,
)
from immich_memories.tracks import rules
from immich_memories.tracks.pictures import is_placed

if TYPE_CHECKING:
    from immich_memories.route_map.stretches import Surfaced, Surfaces
    from immich_memories.tracks.routes import RouteDay

__all__ = ["RoutePassages", "route_passages"]


@dataclass(frozen=True, slots=True)
class _At:
    """Where on the way a picture was taken: the seconds of the pictures' clock and the share of
    the way."""

    moment: float
    share: float


@dataclass(frozen=True, slots=True)
class _Placed:
    """What is on screen, by its first and last shot, and where on the way each was taken. None
    where that is in doubt."""

    first: str
    last: str
    comes: _At | None
    goes: _At | None


@dataclass(frozen=True, slots=True)
class _Gap:
    """Two shots that follow each other, and the way from one's place to the other's."""

    before: str
    after: str
    starts: float
    ends: float
    # Whether the marker has already come in where the first of them was taken.
    after_finish: bool


class RoutePassages:
    """Makes the maps of a film about one outing."""

    switch: str | None = None
    extra_pictures: tuple[str, ...] | None = None

    def __init__(self, day: RouteDay, film: FilmContext, surfaces: Surfaces | None = None) -> None:
        self._day = day
        self._film = film
        self._surfaces = surfaces
        self._placed_at = {
            picture.asset_id: _At(picture.at, picture.share)
            for picture in (*day.pictures, *day.others)
            if is_placed(picture) and day.place_of(picture) is not None
        }

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        if not is_one_event(self._film.product, _days_of(cut)):
            return
        gaps = list(self._gaps([self._placed(screen) for screen in cut.screens()]))
        left = _seconds_for_maps(cut) - MAP_SECONDS + ROUNDING
        if not gaps or left < 0:
            return
        rng = random.Random(f"{cut.seed}|route")
        last = ([gap for gap in gaps if not gap.after_finish] or gaps[:1])[-1]
        yield self._map(last, next(iter(self._facts()), None), rng, whole=True)
        told: set[str] = set()
        for gap, fact in self._worth_telling([gap for gap in gaps if gap is not last]):
            if left < SHORTEST_SECONDS:
                return
            # What a gap tells is its best: with that told before, it has nothing new.
            if fact.word in told:
                continue
            yield self._map(gap, fact, rng, whole=False)
            told.add(fact.word)
            left -= SHORTEST_SECONDS

    def _worth_telling(self, gaps: Sequence[_Gap]) -> list[tuple[_Gap, Surfaced]]:
        """The gaps with something to tell and the best of it, the most worth it first."""
        best = [(gap, facts[0]) for gap in gaps if (facts := self._facts(gap.starts, gap.ends))]
        return sorted(best, key=lambda told: -told[1].score)

    def _facts(self, *between: float) -> list[Surfaced]:
        return [] if self._surfaces is None else self._surfaces.worth_telling(*between)

    def _map(self, gap: _Gap, fact: Surfaced | None, rng: random.Random, *, whole: bool) -> Unit:
        least = WHOLE_AT_LEAST_SECONDS if whole else SHORTEST_SECONDS
        comfortable = MAP_SECONDS if whole else SHORTEST_SECONDS
        options: dict[str, Any] = {
            "day": self._day.day.isoformat(),
            "starts": round(gap.starts, 1),
            "ends": round(gap.ends, 1),
            "whole": whole,
            "seed": rng.randrange(2**31),
            # Degrees the two shots lean at their places on the map.
            "leans": [
                round(rng.choice((-1, 1)) * rng.uniform(*between), 2)
                for between in ((2.0, 6.0), (3.0, 8.0))
            ],
        }
        if fact is not None:
            options["surface"] = {
                "word": fact.word,
                "share": round(fact.share, 4),
                "stretches": [[round(at, 1) for at in stretch] for stretch in fact.stretches],
            }
        needs = Need(0, least / PLANNED_BEAT_SECONDS, comfortable / PLANNED_BEAT_SECONDS)
        return Unit(
            PASSAGE,
            (),
            self._effect(),
            needs=(needs,),
            beside=(gap.before, gap.after),
            options=options,
        )

    def _effect(self) -> str:
        machine = self._film.machine
        slow = machine is not None and machine() is not Machine.GPU
        return ROUTE_ABOVE if slow else ROUTE_TILTED

    def _placed(self, screen: tuple[CutShot, ...]) -> _Placed:
        """A shared screen shrinks and opens as a whole, from the place of the shot beside the
        map."""
        first, last = screen[0].asset_id, screen[-1].asset_id
        return _Placed(first, last, self._placed_at.get(first), self._placed_at.get(last))

    def _gaps(self, screens: list[_Placed]) -> Iterator[_Gap]:
        for one, two in pairwise(screens):
            if one.goes is None or two.comes is None or two.comes.moment <= one.goes.moment:
                continue
            left = (1 - one.goes.share) * self._day.metres
            yield _Gap(
                one.last,
                two.first,
                one.goes.moment,
                two.comes.moment,
                after_finish=left <= rules.EVENT_ENDS_M,
            )


def _seconds_for_maps(cut: SettledCut) -> float:
    """What the film's length gave its maps, or its cut left free of a quarter of it."""
    return max(cut.map_seconds, min(cut.unused_seconds, cut.allowed_seconds * MAPS_SHARE))


def _days_of(cut: SettledCut) -> set[date]:
    return {shot.taken_at.date() for shot in cut.shots if shot.taken_at is not None}


def route_passages(film: FilmContext) -> RoutePassages | None:
    """The maker for a film whose one outing has a recording, None for any other, and where the
    settings allow no map."""
    if not film.maps:
        return None
    from immich_memories.tracks.library import track_library
    from immich_memories.tracks.saved_routes import load_film_routes

    routes = load_film_routes(film.artifact_dir, track_library())
    if len(routes.days) != 1:
        return None
    [day] = routes.days
    surfaces = film.surfaces and film.surfaces([piece.line for piece in day.pieces], day.sport)
    return RoutePassages(day, film, surfaces)
