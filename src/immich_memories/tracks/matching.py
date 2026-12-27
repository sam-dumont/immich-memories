"""Which recordings belong to a film, and what they are to it.

A recording is found by time and confirmed by place: at least one picture was taken where the
recording was at that moment. What a film may then show depends on the trip and on the person,
never on a quota (`rules.py` has the numbers): every day of a journey, the few outings of a
holiday that stood out, one exceptional day of a month, or nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone
from enum import StrEnum
from itertools import groupby
from math import log1p

from immich_memories.analysis.places.home_radius import HOME_RADIUS_KM
from immich_memories.timeperiod import DateRange
from immich_memories.tracks import rules
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import (
    MAX_CLOCK_DIFFERENCE_S,
    PictureFix,
    Pictures,
    clock_difference,
    pictures_along,
)
from immich_memories.tracks.events import Around, Event, event_of, is_long_enough
from immich_memories.tracks.files import Listing, Span
from immich_memories.tracks.journey import DayTravel, journey_days
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import together
from immich_memories.tracks.outings import (
    History,
    Recorded,
    Special,
    added,
    family_of,
    outings_in,
)
from immich_memories.tracks.pictures import (
    RoutePicture,
    When,
    count_on_the_way,
    in_a_batch,
    most_telling_first,
    pictures_on,
)
from immich_memories.tracks.reading import TrackUnreadable
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, UsedTrack, lay_out
from immich_memories.tracks.rules import SportFamily

# An outing nobody photographed is part of a trip when it comes this near to its pictures.
_TRIP_REACH_M = 50_000.0
# Two recordings of the same time are one outing; a watch restarted at once is not.
_OVERLAP_SHARE = 0.1

CaptionsOf = Callable[[tuple[str, ...]], Mapping[str, str]]


class NotUsed(StrEnum):
    """Why a recording from the film's period is not in it."""

    NO_PICTURES = "no_pictures_during_it"
    NO_LOCATION = "pictures_without_location"
    ELSEWHERE = "pictures_taken_elsewhere"
    MOTORISED = "motorised"
    TOO_SHORT = "short"
    ROUTINE = "routine_outing"
    ORDINARY = "ordinary_outing"
    FEW_PICTURES = "few_pictures_on_it"
    NOT_THE_JOURNEY = "outside_the_journey"
    OTHERS_STOOD_OUT = "others_stood_out_more"
    SAME_OUTING = "same_outing_recorded_twice"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class TrackTally:
    """What the run report says about track files: counts and reasons, nothing else."""

    files: int = 0
    unreadable: int = 0
    # Past the limit, not reached yet, and in a folder that is not there now.
    not_read: int = 0
    waiting: int = 0
    away: int = 0
    found: int = 0
    used: int = 0
    role: Role = Role.NONE
    clock_corrected: int = 0
    # Long enough to be an event, with pictures nobody has prepared: unknown, which is not "no".
    event_unknown: int = 0
    not_used: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Film:
    """What a film brings to the search: its period, its pictures, and where home is."""

    windows: tuple[DateRange, ...]
    pictures: Pictures = field(repr=False)
    is_trip: bool = False
    home: tuple[float, float] | None = field(default=None, repr=False)
    # WHY a call: only the pictures around a recording are looked up, a few hundred of a year's.
    captions_of: CaptionsOf = field(default=lambda _: {}, repr=False)
    cameras: HouseholdCameras = field(default_factory=HouseholdCameras, repr=False)
    # The pictures the film shows. Every picture in scope says where people were; only these are
    # named in the result. None allows all of them.
    shown: frozenset[str] | None = None

    def is_foreign(self, fix: PictureFix) -> bool:
        """Whether somebody outside the household took it."""
        return self.cameras.is_foreign(fix.camera)

    def is_own(self, fix: PictureFix) -> bool:
        return not self.is_foreign(fix)

    def covers(self, start: float, end: float) -> bool:
        """Whether any of a recording falls in the film's period, on the pictures' own clock."""
        moments = self._local(start, (start + end) / 2, end)
        return any(window.contains(moment) for window in self.windows for moment in moments)

    def days_of(self, start: float, end: float) -> tuple[date, ...]:
        """The days a recording touches, less those outside the film when it has any inside."""
        first, last = (moment.date() for moment in self._local(start, end))
        touched = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        inside = [
            d for d in touched if any(w.start.date() <= d <= w.end.date() for w in self.windows)
        ]
        return tuple(inside or touched)

    def _local(self, *moments: float) -> list[datetime]:
        middle = (moments[0] + moments[-1]) / 2
        zone = timezone(timedelta(seconds=self.pictures.utc_offset_at(middle)))
        return [datetime.fromtimestamp(moment, tz=zone) for moment in moments]

    @property
    def days(self) -> int:
        """From the day of its first picture to the day of its last."""
        return _days_from_to([_day_of(fix) for fix in self.pictures.fixes])

    def trip_days(self, recorded: Iterable[date]) -> int:
        """How long the trip was, by the days that hold it: some pictures, or a recording.

        One picture with a wrong date, or of the day before, doesn't make it longer.
        """
        taken = Counter(_day_of(fix) for fix in self.pictures.fixes)
        held = {day for day, count in taken.items() if count >= rules.TRIP_DAY_PICTURES}
        return _days_from_to(sorted(held | set(recorded)) or sorted(taken))


def _days_from_to(days: Sequence[date]) -> int:
    return (days[-1] - days[0]).days + 1 if days else 0


def _day_of(fix: PictureFix) -> date:
    return datetime.fromtimestamp(fix.taken + fix.utc_offset, tz=UTC).date()


@dataclass(frozen=True)
class _Outing:
    """One outing that was where the film's pictures are.

    `line` is all of it, to place pictures by; `used` are its recordings, to draw.
    """

    span: Span
    line: Line
    used: tuple[UsedTrack, ...]
    days: tuple[date, ...]
    confirmed: int
    pictures: tuple[RoutePicture, ...] = ()
    event: Event | None = None
    event_checked: bool = True

    @property
    def family(self) -> SportFamily:
        return family_of(self.span)

    @property
    def day(self) -> date:
        return self.days[0]

    @property
    def order(self) -> tuple[int, float, str, float]:
        return (-self.confirmed, -self.line.seconds, self.used[0].track_id, self.line.start)


def match_tracks(
    library: TrackLibrary, film: Film, listing: Listing | None = None
) -> tuple[FilmRoutes, TrackTally]:
    """The film's routes and the count of what was found, used and left out.

    `listing` is what the folders hold, if somebody just looked.
    """
    listing = listing or library.refresh()
    recorded = outings_in(listing.tracks)
    history = History(outing.span for outing in recorded)
    left_out: Counter[NotUsed] = Counter()
    outings = _one_at_a_time(_found(library, recorded, film, left_out), left_out)
    seen = [_with_pictures(outing, film) for outing in outings]
    role, chosen = _choose(seen, film, history, left_out)
    routes = _routes(role, chosen, film, history)
    unknown = sum(1 for outing in seen if not outing.event_checked)
    return routes, replace(_tally(listing, routes, chosen, left_out), event_unknown=unknown)


def _tally(
    listing: Listing, routes: FilmRoutes, kept: Sequence[_Outing], left_out: Counter[NotUsed]
) -> TrackTally:
    return TrackTally(
        files=listing.files,
        unreadable=len(listing.unreadable),
        not_read=listing.ignored,
        waiting=listing.waiting,
        away=listing.away,
        found=len(kept) + left_out.total(),
        used=len(kept),
        role=routes.role,
        clock_corrected=sum(1 for outing in kept if outing.used[0].clock_difference),
        not_used={str(reason): count for reason, count in sorted(left_out.items()) if count},
    )


# --- Found by time, confirmed by place ---


def _found(
    library: TrackLibrary, recorded: Iterable[Recorded], film: Film, left_out: Counter[NotUsed]
) -> Iterable[_Outing]:
    """The outings that belong to the film; a file is opened only when it may."""
    for one in recorded:
        inside = film.covers(one.span.start, one.span.end)
        if not inside and not _may_be_shifted_in(one.span, film):
            continue
        outcome: _Outing | NotUsed | None = _refused_unread(one.span, film)
        if outcome is None:
            lines = _lines_of(library, one)
            outcome = _placed(one, lines, film) if lines else NotUsed.UNREADABLE
        if isinstance(outcome, _Outing):
            yield outcome
        # A recording from outside the period that no clock error brings in was never the film's.
        elif inside:
            left_out[outcome] += 1


def _lines_of(library: TrackLibrary, outing: Recorded) -> list[Line]:
    try:
        return [library.recordings(s.track)[s.number].line for s in outing.stretches]
    except TrackUnreadable:
        return []


def _may_be_shifted_in(span: Span, film: Film) -> bool:
    margin = MAX_CLOCK_DIFFERENCE_S
    return film.covers(span.start - margin, span.end - margin) or film.covers(
        span.start + margin, span.end + margin
    )


def _refused_unread(span: Span, film: Film) -> NotUsed | None:
    """Why the recording can't be in the film, when what is remembered of it already says so."""
    family = family_of(span)
    if family is SportFamily.MOTOR:
        return NotUsed.MOTORISED
    if film.is_trip:
        return None
    if span.metres < min(rules.ROUTE_M[family], rules.EVENT_M.get(family, float("inf"))):
        return NotUsed.TOO_SHORT
    around = film.pictures.during(span.start, span.end, margin=MAX_CLOCK_DIFFERENCE_S)
    return None if around else NotUsed.NO_PICTURES


def _placed(recorded: Recorded, lines: list[Line], film: Film) -> _Outing | NotUsed:
    """Confirm the outing by place, on the pictures' clock when that one differs."""
    difference, line = 0.0, Line.joined(lines)
    during = film.pictures.during(line.start, line.end)
    along = pictures_along(line, during)
    if not along and (found := clock_difference(line, film.pictures, film.is_own)) is not None:
        difference, line = found, line.shifted(found)
        during = film.pictures.during(line.start, line.end)
        along = pictures_along(line, during)
    if not film.covers(line.start, line.end):
        return NotUsed.NO_PICTURES
    if not along and (refused := _unconfirmed(line, during, film)) is not None:
        return refused
    days = film.days_of(line.start, line.end)
    used = tuple(
        UsedTrack(stretch.track.id, own.shifted(difference), difference, days[0])
        for stretch, own in zip(recorded.stretches, lines, strict=True)
    )
    return _Outing(recorded.span, line, used, days, len(along))


def _unconfirmed(line: Line, during: Sequence[PictureFix], film: Film) -> NotUsed | None:
    """Why a recording without a picture on it stays out; None when the trip contains it."""
    if any(fix.position is not None for fix in during):
        return NotUsed.ELSEWHERE
    if film.is_trip and _is_in_the_trip(line, film):
        return None
    return NotUsed.NO_LOCATION if during else NotUsed.NO_PICTURES


def _is_in_the_trip(line: Line, film: Film) -> bool:
    """Whether the outing left home and came near where the trip's pictures were taken."""
    if film.home is not None and line.metres_from(*film.home).max() <= HOME_RADIUS_KM * 1000:
        return False
    placed = film.pictures.placed
    # A trip whose pictures have no position can't say where it was; its days have to do.
    return not placed or any(
        fix.position is not None and line.metres_from(*fix.position).min() <= _TRIP_REACH_M
        for fix in placed[:: max(1, len(placed) // 200)]
    )


def _one_at_a_time(outings: Iterable[_Outing], left_out: Counter[NotUsed]) -> list[_Outing]:
    """Nobody is in two places: of recordings of the same time, the best photographed stays."""
    chosen: list[_Outing] = []
    for outing in sorted(outings, key=lambda o: o.order):
        if any(_same_time(outing.line, other.line) for other in chosen):
            left_out[NotUsed.SAME_OUTING] += 1
        else:
            chosen.append(outing)
    return sorted(chosen, key=lambda o: o.line.start)


def _same_time(one: Line, other: Line) -> bool:
    shared = min(one.end, other.end) - max(one.start, other.start)
    return shared > _OVERLAP_SHARE * min(one.seconds, other.seconds)


def _with_pictures(outing: _Outing, film: Film) -> _Outing:
    """The outing with its pictures along the way, and whether they show an event."""
    line = outing.line
    captions: Mapping[str, str] = {}
    event, checked = None, True
    near = film.pictures.during(line.start, line.end, margin=rules.EVENT_AROUND_S)
    if len(near) >= rules.EVENT_PICTURES and is_long_enough(outing.span):
        late = film.pictures.during(line.start, line.end, margin=rules.OFFICIAL_AROUND_S)
        captions = film.captions_of(tuple(fix.asset_id for fix in late))
        batched = in_a_batch([fix for fix in near if film.is_foreign(fix)])
        around = Around(near, captions, film.is_foreign, batched)
        event = event_of(outing.span, line, around)
        checked = event is not None or around.were_prepared
    pictures = pictures_on(
        line, film.pictures, captions, event=event is not None, foreign=film.is_foreign
    )
    return replace(outing, pictures=pictures, event=event, event_checked=checked)


# --- What they are to the film ---


def _choose(
    outings: Sequence[_Outing], film: Film, history: History, left_out: Counter[NotUsed]
) -> tuple[Role, list[_Outing]]:
    if not film.is_trip:
        return Role.SINGLE_OUTING, _stood_out(
            outings,
            lambda o: _why_not_single(o, history),
            history,
            allowance=_one_per(rules.DAYS_PER_SINGLE, film.days, most=rules.MOST_SINGLES),
            days_apart=rules.SINGLES_APART_DAYS,
            left_out=left_out,
        )
    length = film.trip_days(day for outing in outings for day in outing.days)
    if journey := journey_days(_travel(outings), length):
        in_it = [outing for outing in outings if outing.day in journey]
        left_out[NotUsed.NOT_THE_JOURNEY] += len(outings) - len(in_it)
        return Role.CENTRE, in_it
    if length <= rules.EVENT_STAY_DAYS and any(o.event is not None for o in outings):
        events = [outing for outing in outings if outing.event is not None]
        left_out[NotUsed.OTHERS_STOOD_OUT] += len(outings) - len(events)
        return Role.CENTRE, events
    return Role.HIGHLIGHTS, _stood_out(
        outings,
        lambda o: _why_not_highlight(o, history, of=len(film.pictures.fixes)),
        history,
        allowance=_one_per(rules.DAYS_PER_HIGHLIGHT, length, most=rules.MOST_HIGHLIGHTS),
        always_events=True,
        left_out=left_out,
    )


def _one_per(days: int, length: int, *, most: int) -> int:
    return min(most, max(1, round(length / days)))


def _travel(outings: Sequence[_Outing]) -> Iterable[DayTravel]:
    for day, group in groupby(outings, key=lambda o: o.day):
        spans = [outing.span for outing in group]
        metres = sum(span.metres for span in spans)
        yield DayTravel(day, metres, spans[0].origin, spans[-1].finish)


def _why_not_highlight(outing: _Outing, history: History, *, of: int) -> NotUsed | None:
    """Why a trip of `of` pictures doesn't need this outing on a map."""
    if outing.event is not None:
        return None
    if outing.span.detail == "commuting":
        return NotUsed.ROUTINE
    if outing.span.metres < rules.ROUTE_M[outing.family]:
        return NotUsed.TOO_SHORT
    pictures = count_on_the_way(outing.pictures)
    if history.is_very_long(outing.span):
        return NotUsed.FEW_PICTURES if pictures < rules.VERY_LONG_PICTURES else None
    rank = history.length_rank(outing.span)
    if rank is not None and rank < rules.HIGHLIGHT_LENGTH_SHARE:
        return NotUsed.ORDINARY
    least = max(rules.HIGHLIGHT_PICTURES, rules.HIGHLIGHT_SHARE_OF_PICTURES * of)
    return NotUsed.FEW_PICTURES if pictures < least else None


def _why_not_single(outing: _Outing, history: History) -> NotUsed | None:
    if outing.event is not None:
        return None
    if outing.span.metres < rules.ROUTE_M[outing.family]:
        return NotUsed.TOO_SHORT
    if history.is_routine(outing.span):
        return NotUsed.ROUTINE
    if not history.is_long(outing.span):
        return NotUsed.ORDINARY
    few = count_on_the_way(outing.pictures) < rules.SINGLE_PICTURES
    return NotUsed.FEW_PICTURES if few else None


def _stood_out(
    outings: Sequence[_Outing],
    why_not: Callable[[_Outing], NotUsed | None],
    history: History,
    *,
    allowance: int,
    always_events: bool = False,
    days_apart: int = 1,
    left_out: Counter[NotUsed],
) -> list[_Outing]:
    """At most `allowance` outings, `days_apart` from each other; none is as good an answer as any.

    With `always_events`, an event is never left out for want of room.
    """
    good: list[_Outing] = []
    for outing in outings:
        if (refused := why_not(outing)) is not None:
            left_out[refused] += 1
        else:
            good.append(outing)
    chosen: list[_Outing] = []
    for outing in sorted(good, key=lambda o: _most_special_first(o, history)):
        room = len(chosen) < allowance or (always_events and outing.event is not None)
        if room and all(_days_between(outing, other) >= days_apart for other in chosen):
            chosen.append(outing)
        else:
            left_out[NotUsed.OTHERS_STOOD_OUT] += 1
    return sorted(chosen, key=lambda o: o.line.start)


def _days_between(one: _Outing, other: _Outing) -> int:
    return min(abs((a - b).days) for a in one.days for b in other.days)


def _most_special_first(outing: _Outing, history: History) -> tuple[bool, float, float, str]:
    """Any event first, then by how much it was photographed and how long it was for them."""
    middle = rules.HIGHLIGHT_LENGTH_SHARE
    above = max(0.0, (history.length_rank(outing.span) or middle) - middle)
    weight = log1p(count_on_the_way(outing.pictures)) + rules.LENGTH_WEIGHT * above
    if history.is_very_long(outing.span):
        weight += rules.VERY_LONG_WEIGHT
    return (outing.event is None, -weight, -outing.span.metres, outing.used[0].track_id)


# --- The result ---


def _routes(role: Role, chosen: Sequence[_Outing], film: Film, history: History) -> FilmRoutes:
    pieces = lay_out(track for outing in chosen for track in outing.used)
    days = []
    for day, group in groupby(chosen, key=lambda o: o.day):
        if drawn := tuple(piece for piece in pieces if piece.day == day):
            days.append(_route_day(day, list(group), drawn, film, history))
    return FilmRoutes(role, _compared(days)) if days else FilmRoutes()


def _route_day(
    day: date,
    outings: Sequence[_Outing],
    pieces: tuple[RoutePiece, ...],
    film: Film,
    history: History,
) -> RouteDay:
    longest = max(outings, key=lambda o: o.span.metres)
    event = next((outing.event for outing in outings if outing.event is not None), None)
    pictures = _pictures_of_the_day(outings)

    def shows(picture: RoutePicture) -> bool:
        return film.shown is None or picture.asset_id in film.shown

    return RouteDay(
        day=day,
        days=tuple(sorted({day for outing in outings for day in outing.days})),
        pieces=pieces,
        sport=longest.family,
        metres=sum(outing.span.metres for outing in outings),
        climb=added(*(outing.span.climb for outing in outings)),
        length_by=together(outing.span.length_by for outing in outings),
        timer=added(*(outing.span.timer for outing in outings)),
        special=tuple(_own_special(outings, longest, event, film, history)),
        event=event,
        event_checked=all(outing.event_checked for outing in outings),
        pictures_taken=count_on_the_way(pictures),
        pictures=most_telling_first(p for p in pictures if shows(p)),
        others=most_telling_first(p for p in pictures if not shows(p)),
    )


def _own_special(
    outings: Sequence[_Outing], longest: _Outing, event: Event | None, film: Film, history: History
) -> Iterable[Special]:
    """What makes the day special by itself, against everything else this person recorded."""
    first = film.pictures.fixes[0].taken
    spans = [outing.span for outing in outings]
    if event is not None:
        yield Special.EVENT
    if history.is_long(longest.span):
        yield Special.LONG_FOR_THEM
    if any(history.is_high(span) for span in spans):
        yield Special.HIGH_FOR_THEM
    if history.is_new_place(longest.span, before=first):
        yield Special.NEW_PLACE
    (travel,) = _travel(outings)
    if travel.moves_on:
        yield Special.MOVED_ON


def _pictures_of_the_day(outings: Sequence[_Outing]) -> tuple[RoutePicture, ...]:
    """Each picture once, its share told over all the day's recordings."""
    if len(outings) == 1:
        return outings[0].pictures
    total = sum(outing.span.metres for outing in outings) or 1.0
    found: dict[str, RoutePicture] = {}
    done = 0.0
    for outing in outings:
        for picture in outing.pictures:
            share = round((done + picture.share * outing.span.metres) / total, 4)
            told = replace(picture, share=share)
            known = found.get(picture.asset_id)
            if known is None or known.when is not When.ON_THE_WAY:
                found[picture.asset_id] = told
        done += outing.span.metres
    return tuple(sorted(found.values(), key=lambda p: (p.at, p.taken, p.asset_id)))


def _compared(days: list[RouteDay]) -> tuple[RouteDay, ...]:
    """Name the longest, the highest and the most photographed day, when there are several."""
    if len(days) < 2:
        return tuple(days)
    best = {
        Special.LONGEST: max(days, key=lambda d: d.metres),
        Special.HIGHEST: max(days, key=lambda d: d.climb or 0),
        Special.MOST_PICTURES: max(days, key=lambda d: d.pictures_taken),
    }
    if (best[Special.HIGHEST].climb or 0) < rules.HIGH_CLIMB_M:
        del best[Special.HIGHEST]
    if not best[Special.MOST_PICTURES].pictures_taken:
        del best[Special.MOST_PICTURES]
    return tuple(
        replace(day, special=(*day.special, *(name for name, top in best.items() if top is day)))
        for day in days
    )
