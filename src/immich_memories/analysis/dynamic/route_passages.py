"""Where the maps of recorded outings stand in a film: each between two shots of its outing.

Which days belong on a map was settled before (`tracks.matching`): the one outing of a race day,
those that stood out in a month, a year or a holiday, the days of a journey. The film's selection,
order and groups stay what they are. A map is a `passage` between two shots that already follow
each other: the shot before goes back to the place it was taken at, the marker rides on, the map
stands still with something to read, and the next shot opens at its own place. On its way the
marker may stop where a picture was taken that the film left out, and show it.

Each day gets a map with the day's totals, the most special day first. An automatically sized
film about the journey reserves a whole map for every day with somewhere to put it.
A map in one piece shows the whole route. It stands before the first shot taken at
the finish, or before the last one of the way when there is none; the film still ends on its last
picture. All there is to tell of a way is told on that one map (`generate_route_map`).

The route of a journey is its subject. Otherwise the shots tell whether a film is about its outings
(`_are_the_core`). For a single event the day's pictures count too. In a film about something else the map is as short as it can be
and stops for one picture at most. Otherwise it stops for more, and for each part of the
way it tells of. When there is less time those stops go first, and then the still view at its end
gets shorter; the way is never ridden faster.

A film about its outings may run longer for them where the app chose its length, and up to a length
somebody asked for where its pictures don't fill that. No shot then gives any time (`balance`). In any other film a
map is paid like a group: the film may grow by a sixth, then nearby photos give
a little (`balance`). When that isn't enough there is no map. A central route may cut plainly beside a shot without a known position. The plan keeps the day, the moments, what is told of them and the seed's choices,
never a position: a render reads the way again from the track files.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import cycle, pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

from immich_memories.analysis.clips.budget import NOMINAL_STILL_SECONDS
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import (
    MAPS_SHARE,
    MOST_EXTRA_WITH_MAP,
    PLANNED_BEAT_SECONDS,
    ROUNDING,
    most_about_outing,
)
from immich_memories.analysis.dynamic.units import ABOUT_OUTING, PASSAGE, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import STRANGERS
from immich_memories.processing.join_policy import parse_taken_at
from immich_memories.route_map.course import Course
from immich_memories.route_map.highlights import highlights_on
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.pace import (
    FOLLOWED,
    MAP_SECONDS,
    READ_SECONDS,
    SHORTEST_SECONDS,
    TOLD_AT_MOST,
    WAIT_SECONDS,
    piece_rides,
    piece_seconds,
)
from immich_memories.route_map.plane import Plane
from immich_memories.tracks import rules
from immich_memories.tracks.line import metres_between
from immich_memories.tracks.pictures import is_placed
from immich_memories.tracks.routes import Role

if TYPE_CHECKING:
    from immich_memories.route_map.stretches import Surfaced
    from immich_memories.tracks.routes import RouteDay

__all__ = ["RoutePassages", "route_passages"]

logger = logging.getLogger(__name__)

# How many pictures taken on the way a map stops for: in a film about its outings, and in any other.
# They are this share of the way apart, or they would show one place twice.
_STOPS, _STOPS_BESIDE = 3, 1
_APART = 0.15


@dataclass(frozen=True, slots=True)
class _At:
    """Where on the way a picture was taken: the seconds of the pictures' clock and the share of
    the way."""

    moment: float
    share: float


# Of all of the way, what the marker rides at least on a piece of it: less isn't worth coming back
# to the map for.
_LEAST_RIDDEN = 0.05
# A map with no gap left after the last shot on the way can still finish this close to the end.
_NEAR_FINISH = 0.9
# It stays a film of its pictures: all pieces together take this much of their time at the most.
_OF_ITS_PICTURES = 0.95
# And how much longer the pieces ride where the film has the time, of what they need.
_MORE_OF_IT = 0.15


@dataclass(frozen=True, slots=True)
class _Gap:
    """Two shots that follow each other, and the way from one's place to the other's."""

    before: str
    after: str
    # None for a shot from before the start or after the finish.
    starts: float | None
    ends: float | None
    # Whether the marker has already come in where the first of them was taken.
    after_finish: bool
    between_days: bool = False


class _Stop(NamedTuple):
    """Where a piece of the map gives way to the next shot: how far along the way, and when."""

    gap: _Gap
    share: float
    moment: float
    finishes: bool = False


def _fewer_and_fewer(stops: Sequence[_Stop]) -> Iterator[list[_Stop]]:
    """The stops of a map that comes back, two at the least: as many as leave every piece enough
    new ground, then one less each time."""
    for count in range(len(stops), 1, -1):
        if kept := _closest_to_their_shots(stops, count):
            yield [*kept, stops[-1]]


def _closest_to_their_shots(stops: Sequence[_Stop], count: int) -> list[_Stop]:
    """Each stop opens its own shot. Keep the other shots as near to the preceding stop as
    possible without speeding through short stretches. Only the finish may cover less ground."""
    shares = [stop.share for stop in stops[:-1]]
    least = max(_LEAST_RIDDEN, 0.4 / count)

    def lag(since: int, at: int) -> float:
        """How far the shots ahead of the marker are from it until the map returns."""
        return sum(share - shares[since] for share in shares[since + 1 : at])

    # The marker is at the start for the opening pictures before the first stop.
    ways = {at: (sum(shares[:at]), [at]) for at, share in enumerate(shares) if share >= least}
    for _ in range(count - 2):
        further = {
            at: [
                (off + lag(since, at), [*kept, at])
                for since, (off, kept) in ways.items()
                if share - shares[since] >= least
            ]
            for at, share in enumerate(shares)
        }
        ways = {at: min(each) for at, each in further.items() if each}
    choices = [(off + lag(at, len(shares)), kept) for at, (off, kept) in ways.items()]
    return [stops[at] for at in min(choices)[1]] if choices else []


def _covers(piece: tuple[float, float]) -> float:
    since, until = piece
    return until - since


class RoutePassages:
    """Makes the maps of the outings a film has recordings of."""

    extra_pictures: tuple[str, ...] | None = ()

    def __init__(
        self,
        days: Sequence[RouteDay],
        film: FilmContext,
        *,
        one_event: bool = False,
        role: Role = Role.NONE,
    ) -> None:
        """`days` in map priority order, with the role the recordings play in the film."""
        self._days = [_Outing(day, film) for day in days]
        self._film, self._one_event, self._role = film, one_event, role

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        rng = random.Random(f"{cut.seed}|route")
        # Beside the rest of a film a map says what it has to and goes.
        trip = self._role in {Role.CENTRE, Role.HIGHLIGHTS}
        central = self._role is Role.CENTRE and self._film.automatic_length
        core = central or _are_the_core(self._days, cut, one_event=self._one_event)
        longer = self._longer(cut) if core and (self._one_event or trip) else 0.0
        about = {ABOUT_OUTING: longer} if longer else {}
        left = (longer or cut.seconds * MAPS_SHARE / (1 - MAPS_SHARE)) + ROUNDING
        journey = []
        if core and self._one_event and len(self._days) == 1:
            if self._film.automatic_length:
                # A long clip gives the marker no more places to stop than a photo.
                # Allow a photo's time per screen, always enough for one whole map.
                allowance = max(MAP_SECONDS, len(cut.screens()) * NOMINAL_STILL_SECONDS)
                left = min(left, allowance + ROUNDING)
            journey = self._journey(self._days[0], cut, left, about, rng)
        yield from journey or self._one_each(cut, left, about, rng, core=core)

    def _one_each(
        self,
        cut: SettledCut,
        left: float,
        about: Mapping[str, float],
        rng: random.Random,
        *,
        core: bool,
    ) -> Iterator[Unit]:
        """A map of all of the way for each outing, while there is time."""
        # From one map of the film to the next the camera does the other thing.
        follows = cycle(random.Random(f"{cut.seed}|route camera").sample((True, False), 2))
        whole = MAP_SECONDS if core else SHORTEST_SECONDS
        mapped = [
            (outing, gap)
            for outing in self._days
            if (gap := outing.last_gap(cut, central=bool(about)))
        ]
        left, about = self._map_time(cut, mapped, left, about)
        reserved = sum(len(o.landmarks) for o, _ in mapped) if core else 0
        for number, (outing, last) in enumerate(mapped, 1):
            if left < SHORTEST_SECONDS:
                return
            unit = self._map(outing, last, rng)
            # Each outing has its map before one of them stops for anything.
            spare = max(0.0, left - whole * (len(mapped) - number + 1))
            for_pictures = max(0.0, spare - reserved * READ_SECONDS)
            stops = min(_STOPS if core else _STOPS_BESIDE, int(for_pictures / WAIT_SECONDS))
            early = outing.landmarks if core else ()
            reserved -= len(early)
            follow = next(follows) and not any(at < 1 - FOLLOWED for at in early)
            shown, follow = self._pictures(outing, cut, stops, unit, follow)
            unit = replace(
                unit, options={**unit.options, "follows": follow, "whole": True, **about}
            )
            spare = max(0.0, spare - len(shown) * WAIT_SECONDS - reserved * READ_SECONDS)
            reads = min(outing.reads(follow), int(spare / READ_SECONDS)) if core else 0
            # The film takes the first of these it has time for.
            for many in range(len(shown), -1, -1):
                rows = sorted(shown[:many], key=lambda row: row.options["at"])
                needs = _needs(many, whole, reads * READ_SECONDS)
                yield replace(unit, pictures=tuple(rows), needs=needs)
            left -= min(left, whole + reads * READ_SECONDS + len(shown) * WAIT_SECONDS)

    def _pictures(
        self, outing: _Outing, cut: SettledCut, stops: int, unit: Unit, follow: bool
    ) -> tuple[list[Picture], bool]:
        # A following camera sees only the end of the way. Several photos need an overview.
        shown = outing.pictures(cut, stops, near_the_end=False)
        if not follow or len(shown) >= 2 or not self._can_follow(unit):
            return shown, False
        return outing.pictures(cut, stops, near_the_end=True) or shown, True

    def _map_time(
        self,
        cut: SettledCut,
        mapped: Sequence[tuple[_Outing, _Gap]],
        left: float,
        about: Mapping[str, float],
    ) -> tuple[float, Mapping[str, float]]:
        """Reserve a whole map per day, counting lost crossfades only in the film's length."""
        if not about or not self._film.automatic_length:
            return left, about
        overlap = {shot.asset_id: shot.overlap_after for shot in cut.shots}
        maps = sum(MAP_SECONDS + READ_SECONDS * len(outing.landmarks) for outing, _ in mapped)
        extra = maps + sum(overlap[gap.before] for _, gap in mapped)
        return max(left, maps + ROUNDING), {ABOUT_OUTING: max(about[ABOUT_OUTING], extra)}

    def _journey(
        self,
        outing: _Outing,
        cut: SettledCut,
        left: float,
        about: Mapping[str, float],
        rng: random.Random,
    ) -> list[Unit]:
        """One map that comes back through a film about its outing: it rides to where the next
        shot was taken, gives way to it, and goes on from there. None when there is only time
        or reason for one piece."""
        told = outing.told()
        left = min(left, _OF_ITS_PICTURES * cut.seconds)
        for stops in _fewer_and_fewer(outing.stops(cut)):
            pieces = list(pairwise([0.0, *(stop.share for stop in stops)]))
            lasts = [
                piece_seconds(_covers(piece), last=number == len(pieces))
                + READ_SECONDS * sum(piece[0] < share <= piece[1] for share in told)
                for number, piece in enumerate(pieces, 1)
            ]
            if sum(lasts) <= left:
                break
        else:
            return []
        # What is over goes to the pieces, some more to one than to another.
        weights = [rng.random() for _ in stops]
        over = min(left - sum(lasts), _MORE_OF_IT * sum(map(piece_rides, map(_covers, pieces))))
        seed, units = rng.randrange(2**31), []
        since = None
        for number, (stop, seconds, weight) in enumerate(zip(stops, lasts, weights, strict=True)):
            until = None if stop.finishes else stop.moment
            # The map goes on from where the marker is, and the next shot opens at its own place.
            unit = self._map(outing, replace(stop.gap, starts=None), rng)
            piece = {"number": number, "since": since, "until": until}
            if number == len(stops) - 1 and not stop.finishes:
                # The fitter must tell an intentional stop from a missing final piece.
                piece["stops_here"] = True
            options = {**unit.options, "seed": seed, "follows": False, "piece": piece, **about}
            most = seconds + over * weight / sum(weights)
            need = Need(0, seconds / PLANNED_BEAT_SECONDS, most / PLANNED_BEAT_SECONDS)
            units.append(replace(unit, options=options, needs=(need,)))
            since = until
        return units

    def _longer(self, cut: SettledCut) -> float:
        """The seconds a film about its outing may run past its cut, when that is more than any film
        may. One of an asked length gets what was asked for and its pictures don't fill."""
        if self._film.automatic_length:
            return most_about_outing(cut.seconds)
        unused = cut.unused_seconds
        least = max(SHORTEST_SECONDS, cut.seconds * MOST_EXTRA_WITH_MAP)
        return unused if unused >= least else 0.0

    def _map(self, outing: _Outing, gap: _Gap, rng: random.Random) -> Unit:
        options: dict[str, Any] = {
            "day": outing.day.day.isoformat(),
            "starts": None if gap.starts is None else round(gap.starts, 1),
            "ends": None if gap.ends is None else round(gap.ends, 1),
            "seed": rng.randrange(2**31),
            # Degrees the two shots lean at their places on the map.
            "leans": [
                round(rng.choice((-1, 1)) * rng.uniform(*between), 2)
                for between in ((2.0, 6.0), (3.0, 8.0))
            ],
        }
        if gap.between_days:
            options["between_days"] = True
        for name, fact in zip(("surface", "second_surface"), outing.facts, strict=False):
            options[name] = _kept(fact)
        return Unit(
            PASSAGE,
            (),
            self._effect(),
            needs=_needs(0, SHORTEST_SECONDS),
            beside=(gap.before, gap.after),
            options=options,
        )

    def _can_follow(self, unit: Unit) -> bool:
        """The same ride is shown by a camera that stands still where one that rides along would
        take too long to draw."""
        can = self._film.maps_can_follow
        if unit.effect != ROUTE_TILTED or can is None or can():
            return True
        logger.info("The camera of a map stands still: one that moves takes too long to draw here")
        return False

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

    def stops(self, cut: SettledCut) -> list[_Stop]:
        """The places between two screens where a map that comes back can stand, on the way in the
        film's order: before each shot taken further along, then in the first free gap after
        the last shot on the way. Without one the marker stays with that shot unless close."""
        gaps = [(one[-1], two[0]) for one, two in pairwise(cut.screens())]
        ways = [
            (before, after, self._on_the_way(before.asset_id), self._on_the_way(after.asset_id))
            for before, after in gaps
        ]
        # The final screen only ever stands on the right of a gap.
        lasts = max(
            (
                n + int(comes is not None)
                for n, (_, _, goes, comes) in enumerate(ways)
                if goes or comes
            ),
            default=-1,
        )
        found: list[_Stop] = []
        share = 0.0
        for number, (before, after, goes, comes) in enumerate(ways):
            if after.card is not None:
                continue
            starts, names = goes.moment if goes else None, (before.asset_id, after.asset_id)
            if comes is not None and comes.share > share:
                share = comes.share
                found.append(_Stop(_Gap(*names, starts, comes.moment, False), share, comes.moment))
            elif comes is None and 0 <= lasts <= number:
                return [*found, _Stop(_Gap(*names, starts, None, True), 1.0, 0.0, finishes=True)]
        if found and share >= _NEAR_FINISH:
            found[-1] = found[-1]._replace(share=1.0, finishes=True)
        return found

    def _on_the_way(self, asset_id: str) -> _At | None:
        """Where on the way a shot was taken, None before the start and from the finish on."""
        at = self._placed_at.get(asset_id)
        there = at is not None and at.share > 0
        if at is None or not there or (1 - at.share) * self.day.metres <= rules.EVENT_ENDS_M:
            return None
        return at

    @cached_property
    def landmarks(self) -> list[float]:
        """The named parts that need time before the camera leaves them behind."""
        if not self._film.route_stops:
            return []
        lines = [piece.line for piece in self.day.pieces]
        course = Course.of(lines, Plane.around(lines))
        stops = self._film.route_stops(self.day, course, self.facts)
        return [stop / course.length for stop in stops] if course.length else []

    def told(self) -> list[float]:
        """How far along the way each part ends that a map tells something of, as shares."""
        if self.landmarks:
            return self.landmarks
        lines = [piece.line for piece in self.day.pieces]
        course = Course.of(lines, Plane.around(lines))
        parts = highlights_on(self.day, course)[: max(0, TOLD_AT_MOST - len(self.facts))]
        return [part.until / course.length for part in parts]

    def reads(self, follow: bool) -> int:
        """How many parts of the way a map tells something of, each worth a moment to be read."""
        return sum(share >= (1 - FOLLOWED if follow else 0.0) for share in self.told())

    @cached_property
    def facts(self) -> list[Surfaced]:
        """What the ground was, the most worth telling first. Asked only for an outing that gets a
        map."""
        lines = [piece.line for piece in self.day.pieces]
        surfaces = self._film.surfaces(lines, self.day.sport) if self._film.surfaces else None
        return surfaces.worth_telling() if surfaces else []

    def pictures(self, cut: SettledCut, most: int, *, near_the_end: bool) -> list[Picture]:
        """Pictures of the way that the film left out and may show, the best first: a starred one,
        then in the film's own order, each at another place of the way."""
        there = [
            extra
            for extra in cut.material.extras
            if extra.asset_id in self._placed_at
            and 0 < self._placed_at[extra.asset_id].share < 1
            and extra.who != STRANGERS
        ]
        if near_the_end:
            there = [e for e in there if self._placed_at[e.asset_id].share >= 1 - FOLLOWED]
        shown: list[Picture] = []
        shares: list[float] = []
        for extra in sorted(there, key=lambda extra: not extra.starred):
            at = self._placed_at[extra.asset_id]
            if len(shown) < most and all(abs(at.share - other) >= _APART for other in shares):
                shares.append(at.share)
                options = {"at": round(at.moment, 1)}
                shown.append(
                    Picture(
                        extra.asset_id, "extra", taken_at=extra.taken.isoformat(), options=options
                    )
                )
        return shown

    def last_gap(self, cut: SettledCut, *, central: bool) -> _Gap | None:
        """The last gap on the way, or the first at the finish if all shots are there."""
        gaps = list(self.gaps(cut))
        if gaps:
            return next((gap for gap in reversed(gaps) if not gap.after_finish), gaps[0])
        if not central:
            return None
        return self._on_its_day(cut) or self._between_days(cut)

    def _between_days(self, cut: SettledCut) -> _Gap | None:
        """A day with no selected shot still goes before the following day's card."""
        for one, two in pairwise(cut.screens()):
            before, after = one[-1], two[0]
            if (
                before.taken_at
                and after.taken_at
                and before.taken_at.date() < self.day.day < after.taken_at.date()
            ):
                return _Gap(before.asset_id, after.asset_id, None, None, False, between_days=True)
        return None

    def _on_its_day(self, cut: SettledCut) -> _Gap | None:
        """Prefer a gap with one known position. A missing position takes a plain cut."""
        choices = []
        for one, two in pairwise(cut.screens()):
            before, after = one[-1], two[0]
            if after.card or not before.taken_at or not after.taken_at:
                continue
            if before.taken_at.date() != self.day.day or after.taken_at.date() != self.day.day:
                continue
            goes = self._placed_at.get(before.asset_id)
            comes = self._placed_at.get(after.asset_id)
            if goes and comes:
                continue
            choices.append(
                _Gap(
                    before.asset_id,
                    after.asset_id,
                    goes.moment if goes else None,
                    comes.moment if comes else None,
                    False,
                )
            )
        return max(
            reversed(choices),
            key=lambda gap: gap.starts is not None or gap.ends is not None,
            default=None,
        )

    def gaps(self, cut: SettledCut) -> Iterator[_Gap]:
        """The places between two screens of the outing, the second not taken before the first on
        the way. Two at the same place will do: the map shows all of the way.

        None beside a card, which can be a map itself.
        """
        for one, two in pairwise(cut.screens()):
            before, after = one[-1], two[0]
            if after.card is not None:
                continue
            # A shared screen shrinks and opens as a whole.
            goes = self._placed_at.get(before.asset_id)
            comes = self._placed_at.get(after.asset_id)
            if goes is None or comes is None or comes.moment < goes.moment:
                continue
            left = (1 - goes.share) * self.day.metres
            yield _Gap(
                before.asset_id,
                after.asset_id,
                goes.moment,
                comes.moment,
                after_finish=left <= rules.EVENT_ENDS_M,
            )


def _needs(pictures: int, whole: float, reads: float = 0.0) -> tuple[Need, ...]:
    """What a map needs with that many pictures, and with each of them less. One that shows none may
    have a shorter view at its end."""
    return tuple(
        Need(
            many,
            (whole + many * WAIT_SECONDS if many else SHORTEST_SECONDS) / PLANNED_BEAT_SECONDS,
            (whole + many * WAIT_SECONDS + reads) / PLANNED_BEAT_SECONDS,
        )
        for many in range(pictures + 1)
    )


def _at_endpoint(shot: CutShot, day: RouteDay) -> bool:
    """A picture at the start or finish can fall one GPS sample outside the recorded line.

    Count it towards the subject of the film only. It has no recorded point to draw from.
    Use the original timestamp with its zone, as the cut's wall clock drops that offset.
    """
    taken = parse_taken_at(shot.facts.get("taken"))
    if taken is None or shot.place is None or not day.pieces:
        return False
    moment = taken.timestamp()
    for piece, at, next_to, sign in ((day.pieces[0], 0, 1, -1), (day.pieces[-1], -1, -2, 1)):
        line = piece.line
        if len(line) < 2:
            continue
        # A long gap at the edge cannot extend the day by more than its usual interval.
        interval = min(abs(line.times[at] - line.times[next_to]), line.seconds / (len(line) - 1))
        if 0 < sign * (moment - line.times[at]) <= interval:
            away = metres_between(line.latitudes[at], line.longitudes[at], *shot.place)
            return bool(away <= rules.OFFICIAL_NEAR_M)
    return False


def _are_the_core(outings: Sequence[_Outing], cut: SettledCut, *, one_event: bool) -> bool:
    """Whether the film is about these outings, or they are a part of a film about more: at least
    half the screen time, or for one event, most of the shots or the day's pictures. A long speech
    need not outweigh a day of pictures taken along the way."""
    if one_event and any(outing.day.most_of_its_day for outing in outings):
        return True
    theirs = {
        picture.asset_id
        for outing in outings
        for picture in (*outing.day.pictures, *outing.day.others)
    }
    along = [
        shot
        for shot in cut.shots
        if shot.asset_id in theirs
        or (one_event and any(_at_endpoint(shot, outing.day) for outing in outings))
    ]
    if one_event and 2 * len(along) > len(cut.shots):
        return True
    shown = sum(shot.seconds for shot in cut.shots)
    return 2 * sum(shot.seconds for shot in along) >= shown > 0


def _kept(fact: Surfaced) -> dict[str, Any]:
    return {
        "word": fact.word,
        "share": round(fact.share, 4),
        "stretches": [[round(at, 1) for at in stretch] for stretch in fact.stretches],
    }


def route_passages(film: FilmContext) -> RoutePassages | None:
    """The maker for a film with recordings that belong on a map (`tracks.matching`), None for
    any other."""
    from immich_memories.tracks.library import track_library
    from immich_memories.tracks.saved_routes import load_film_routes

    routes = load_film_routes(film.artifact_dir, track_library())
    if not routes.days:
        return None
    return RoutePassages(
        routes.most_special_first,
        film,
        one_event=routes.one_event,
        role=routes.role,
    )
