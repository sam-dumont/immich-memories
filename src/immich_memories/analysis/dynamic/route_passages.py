"""Where the maps of recorded outings stand in a film: each between two shots of its outing.

Which days belong on a map was settled before (`tracks.matching`): the one outing of a race day,
those that stood out in a month, a year or a holiday, the days of a journey. The film's selection,
order and groups stay what they are. A map is a `passage` between two shots that already follow
each other: the shot before goes back to the place it was taken at, the marker rides on, the map
stands still with something to read, and the next shot opens at its own place.

Each day gets a map of its whole route with the day's totals, ridden from its start to its
finish, the most special day first, while there is time. It stands before the first shot taken at
the finish, or before the last one of the way when there is none; the film still ends on its last
picture. In a film about one event more maps tell what is worth knowing of the way between their two shots
(`route_map.stretches`), the most first, and never the same thing twice. Where nothing is, there
is none.

No film is planned longer for its maps. They take what the finished cut left free, the photos
around them give a little, and the film gets up to a sixth longer, a short one some seconds more
(`balance`). When that isn't enough there is no map. Where the place of a shot is in doubt it has
no map beside it. The plan keeps the day, the moments, what is told of them and the seed's
choices, never a position: a render reads the way again from the track files.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS, ROUNDING
from immich_memories.analysis.dynamic.units import PASSAGE, Need, Unit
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

# What the maps may take of a film at most.
MAPS_SHARE = 0.25


@dataclass(frozen=True, slots=True)
class _At:
    """Where on the way a picture was taken: the seconds of the pictures' clock and the share of
    the way."""

    moment: float
    share: float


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
    """Makes the maps of the outings a film has recordings of."""

    extra_pictures: tuple[str, ...] | None = None

    def __init__(self, days: Sequence[RouteDay], film: FilmContext) -> None:
        """`days` in the order they get a map while there is time."""
        self._days = [_Outing(day, film) for day in days]
        self._film = film

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        rng = random.Random(f"{cut.seed}|route")
        event = self._about_one_event(cut)
        left = cut.seconds * MAPS_SHARE / (1 - MAPS_SHARE) + ROUNDING
        between: list[tuple[_Outing, _Gap]] = []
        for outing in self._days:
            gaps = list(outing.gaps(cut))
            if not gaps:
                continue
            if left < MAP_SECONDS:
                return
            last = ([gap for gap in gaps if not gap.after_finish] or gaps[:1])[-1]
            yield self._map(outing, last, next(iter(outing.facts()), None), rng, whole=True)
            left -= MAP_SECONDS
            between += [(outing, gap) for gap in gaps if gap is not last]
        if not event or left < SHORTEST_SECONDS:
            return
        told: set[str] = set()
        for outing, gap, fact in _worth_telling(between):
            if left < SHORTEST_SECONDS:
                return
            # What a gap tells is its best: with that told before, it has nothing new.
            if fact.word in told:
                continue
            yield self._map(outing, gap, fact, rng, whole=False)
            told.add(fact.word)
            left -= SHORTEST_SECONDS

    def _about_one_event(self, cut: SettledCut) -> bool:
        return is_one_event(
            self._film.product, {s.own_date.date() for s in cut.shots if s.own_date}
        )

    def _map(
        self,
        outing: _Outing,
        gap: _Gap,
        fact: Surfaced | None,
        rng: random.Random,
        *,
        whole: bool,
    ) -> Unit:
        least = WHOLE_AT_LEAST_SECONDS if whole else SHORTEST_SECONDS
        comfortable = MAP_SECONDS if whole else SHORTEST_SECONDS
        options: dict[str, Any] = {
            "day": outing.day.day.isoformat(),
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
        return ROUTE_TILTED if self._film.may_have(ROUTE_TILTED) else ROUTE_ABOVE


class _Outing:
    """One recorded day, and where in the film a map of it may stand."""

    def __init__(self, day: RouteDay, film: FilmContext) -> None:
        self.day = day
        self._film = film
        self._placed_at = {
            picture.asset_id: _At(picture.at, picture.share)
            for picture in (*day.pictures, *day.others)
            if is_placed(picture) and day.place_of(picture) is not None
        }

    def facts(self, *between: float) -> list[Surfaced]:
        return self._surfaces.worth_telling(*between) if self._surfaces else []

    @cached_property
    def _surfaces(self) -> Surfaces | None:
        """Asked once, and only for an outing that gets a map."""
        lines = [piece.line for piece in self.day.pieces]
        return self._film.surfaces(lines, self.day.sport) if self._film.surfaces else None

    def gaps(self, cut: SettledCut) -> Iterator[_Gap]:
        """The places between two screens of the outing, the way going on from one to the other.

        None beside a card, which can be a map itself.
        """
        for one, two in pairwise(cut.screens()):
            before, after = one[-1], two[0]
            if after.card is not None:
                continue
            # A shared screen shrinks and opens as a whole.
            goes = self._placed_at.get(before.asset_id)
            comes = self._placed_at.get(after.asset_id)
            if goes is None or comes is None or comes.moment <= goes.moment:
                continue
            left = (1 - goes.share) * self.day.metres
            yield _Gap(
                before.asset_id,
                after.asset_id,
                goes.moment,
                comes.moment,
                after_finish=left <= rules.EVENT_ENDS_M,
            )


def _worth_telling(
    gaps: Iterable[tuple[_Outing, _Gap]],
) -> list[tuple[_Outing, _Gap, Surfaced]]:
    """The gaps with something to tell and the best of it, the most worth it first."""
    best = [
        (outing, gap, facts[0])
        for outing, gap in gaps
        if (facts := outing.facts(gap.starts, gap.ends))
    ]
    return sorted(best, key=lambda told: -told[2].score)


def route_passages(film: FilmContext) -> RoutePassages | None:
    """The maker for a film with recordings that belong on a map (`tracks.matching`), None for
    any other."""
    from immich_memories.tracks.library import track_library
    from immich_memories.tracks.saved_routes import load_film_routes

    routes = load_film_routes(film.artifact_dir, track_library())
    return RoutePassages(routes.most_special_first, film) if routes.days else None
