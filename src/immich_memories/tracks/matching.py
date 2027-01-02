"""Which recordings belong to a film, and what they are to it.

A recording is found by time and confirmed by place: at least one picture was taken where the
recording was at that moment. What a film may then show depends on the trip and on the person,
never on how they moved: every day of a journey, the outing a film of one day is about, the few that
stood out in a longer one (`standing_out`), or nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone
from enum import StrEnum
from functools import cached_property
from itertools import groupby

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
from immich_memories.tracks.events import Around, Event, event_of
from immich_memories.tracks.files import Listing, Span
from immich_memories.tracks.journey import DayTravel, journey_days
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import together
from immich_memories.tracks.outings import (
    Recorded,
    Special,
    added,
    family_of,
    outings_in,
    speed_of,
)
from immich_memories.tracks.pictures import (
    RoutePicture,
    When,
    count_on_the_way,
    in_a_batch,
    most_telling_first,
    pictures_on,
)
from immich_memories.tracks.power import power_for_map
from immich_memories.tracks.reading import TrackUnreadable
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, UsedTrack, lay_out
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.standing_out import History, Standing, are_alike, rank_among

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
    # With enough pictures to tell an event, which nobody has prepared: unknown, which is not "no".
    event_unknown: int = 0
    not_used: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Film:
    """What a film brings to the search: its period, its pictures, and where home is."""

    windows: tuple[DateRange, ...]
    pictures: Pictures = field(repr=False)
    is_trip: bool = False
    # A film of one day or one event: what it is about was settled when it was asked for.
    is_one_event: bool = False
    home: tuple[float, float] | None = field(default=None, repr=False)
    # WHY a call: only the pictures around a recording are looked up, a few hundred of a year's.
    captions_of: CaptionsOf = field(default=lambda _: {}, repr=False)
    cameras: HouseholdCameras = field(default_factory=HouseholdCameras, repr=False)
    # The pictures the film shows. Every picture in scope says where people were; only these are
    # named in the result. None allows all of them.
    shown: frozenset[str] | None = None

    def is_foreign(self, fix: PictureFix) -> bool:
        """Whether somebody outside the household is known to have taken it."""
        return self.cameras.is_foreign(fix.camera, fix.day)

    def is_own(self, fix: PictureFix) -> bool:
        return self.cameras.is_own(fix.camera, fix.day)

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

    @cached_property
    def taken_on(self) -> Counter[date]:
        """How many pictures each day has."""
        return Counter(_day_of(fix) for fix in self.pictures.fixes)

    def trip_days(self, recorded: Iterable[date]) -> int:
        """How long the trip was, by the days that hold it: some pictures, or a recording.

        One picture with a wrong date, or of the day before, doesn't make it longer.
        """
        taken = self.taken_on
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
    seen = _matched(library, recorded, film, left_out)
    role, chosen = _choose(seen, film, history, left_out)
    routes = _routes(role, chosen, film, history)
    unknown = sum(1 for outing in seen if not outing.event_checked)
    return routes, replace(_tally(listing, routes, chosen, left_out), event_unknown=unknown)


def _matched(
    library: TrackLibrary, recorded: Sequence[Recorded], film: Film, left_out: Counter[NotUsed]
) -> list[_Outing]:
    outings = _one_at_a_time(_found(library, recorded, film, left_out), left_out)
    return [_with_pictures(outing, film) for outing in outings]


@dataclass(frozen=True)
class Standout:
    """The recording on the pictures' clock, and the pictures that can belong to it."""

    window: tuple[datetime, datetime]
    members: frozenset[str] = field(repr=False)
    activity: str


def standout_outings(
    library: TrackLibrary, recorded: Sequence[Recorded], film: Film
) -> dict[date, Standout]:
    """One proposal per day, each held to the bar for a film's first map.

    A year's films don't compete for the three map slots of a single film. They still
    compare with all the same recordings and all the year's photographed days.
    """
    history = History(outing.span for outing in recorded)
    seen = _matched(library, recorded, film, Counter())
    windows = {}
    for day, group in groupby(seen, key=lambda outing: outing.day):
        photographed = [outing for outing in group if count_on_the_way(outing.pictures)]
        for outing in _stood_out(photographed, film, history, Counter()):
            windows[day] = _standout(outing, film)
    return windows


def outing_of_the_day(
    library: TrackLibrary, recorded: Sequence[Recorded], film: Film, day: date
) -> Standout | None:
    """Of a requested day's outings, keep the most photographed if it fills the day."""
    candidates = (
        (outing, _standout(outing, film))
        for outing in _matched(library, recorded, film, Counter())
        if outing.day == day
    )
    best = max(candidates, key=lambda pair: len(pair[1].members), default=None)
    if best is None:
        return None
    outing, proposal = best
    if len(proposal.members) <= rules.DAY_PICTURE_SHARE * film.taken_on[day]:
        return None
    on_foot = outing.family in {SportFamily.FOOT, SportFamily.RUN}
    if outing.span.metres < (rules.DAY_ON_FOOT_M if on_foot else rules.DAY_OTHER_M):
        return None
    # A short race can be long for a run even when most recordings are longer bike rides.
    history = History(one.span for one in recorded)
    return proposal if history.length_rank(outing.span) >= rules.DAY_LENGTH_RANK else None


def _standout(outing: _Outing, film: Film) -> Standout:
    """Keep the recording and extend the scan's fetch window only to pictures that belong."""
    line = outing.line
    nearby = film.pictures.during(line.start, line.end, margin=timedelta(days=1).total_seconds())
    members = [
        fix
        for fix in nearby
        if fix.day in outing.days and _belongs_to_outing(line, fix, film.is_foreign(fix))
    ]
    first = min(line.start, members[0].taken) if members else line.start
    last = max(line.end, members[-1].taken) if members else line.end
    start, end = film._local(first, last)
    return Standout((start, end), frozenset(fix.asset_id for fix in members), _activity(outing))


def _activity(outing: _Outing) -> str:
    # A ride on the map includes horses and skates. Only the recording can say bicycle.
    sport = outing.span.sport
    family = outing.family
    if family == SportFamily.RIDE and sport in {"cycling", "e_biking", "biking", "bike"}:
        return "ride"
    if family == SportFamily.RUN and sport in {"run", "running"}:
        return "run"
    if family == SportFamily.FOOT:
        return {"walking": "walk", "walk": "walk", "hiking": "hike", "hike": "hike"}.get(
            sport, "other"
        )
    if family != SportFamily.OTHER and sport in {"alpine_skiing", "cross_country_skiing", "skiing"}:
        return "ski"
    return "other"


def _belongs_to_outing(line: Line, fix: PictureFix, foreign: bool) -> bool:
    during = line.start <= fix.taken <= line.end
    if fix.position is None:
        return during
    distances = line.metres_from(*fix.position)
    if during:
        return bool(distances.min() <= rules.OWN_REACH_M)
    # A photographer's export can be hours off. A later meal on the route isn't the ride.
    if distances.min() <= rules.OFFICIAL_NEAR_M:
        margin = rules.OFFICIAL_AROUND_S if foreign else rules.EVENT_AROUND_S
        return line.start - margin <= fix.taken <= line.end + margin
    # Changing and celebrating can take place a little off the course. Time alone
    # would bring in another camera's pictures from home.
    if fix.taken < line.start:
        return line.start - fix.taken <= rules.EVENT_AROUND_S and bool(
            distances[0] <= rules.EVENT_ENDS_M
        )
    return fix.taken - line.end <= rules.EVENT_AROUND_S and bool(
        distances[-1] <= rules.EVENT_ENDS_M
    )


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
    if film.is_trip:
        return None
    around = film.pictures.during(span.start, span.end, margin=MAX_CLOCK_DIFFERENCE_S)
    return None if around else NotUsed.NO_PICTURES


def _placed(recorded: Recorded, lines: list[Line], film: Film) -> _Outing | NotUsed:
    """Confirm the outing by place, on the pictures' clock when that one differs."""
    difference, line = 0.0, Line.joined(lines)
    during = film.pictures.during(line.start, line.end)
    along = pictures_along(line, during)
    if not along:
        difference = clock_difference(line, film.pictures, film.is_own) or 0.0
    # A warm-up can settle the camera clock, but only the retained route can confirm the outing.
    event_parts = film.is_one_event and len(lines) > 1
    if event_parts:
        recorded, lines = _event_recording(recorded, lines)
    if difference or event_parts:
        line = Line.joined(lines).shifted(difference)
        during = film.pictures.during(line.start, line.end)
        along = pictures_along(line, during)
    if not film.covers(line.start, line.end):
        return NotUsed.NO_PICTURES
    if not along and (refused := _unconfirmed(line, during, film)) is not None:
        return refused
    days = film.days_of(line.start, line.end)
    used = tuple(
        UsedTrack(
            stretch.track.id,
            power_for_map(own, stretch.span.sport, stretch.span.detail).shifted(difference),
            difference,
            days[0],
        )
        for stretch, own in zip(recorded.stretches, lines, strict=True)
    )
    return _Outing(recorded.span, line, used, days, len(along))


def _event_recording(recorded: Recorded, lines: list[Line]) -> tuple[Recorded, list[Line]]:
    """Work in from each end so a slow stretch in the middle never leaves a gap."""
    stretches = recorded.stretches
    main = max(range(len(stretches)), key=lambda i: stretches[i].span.metres)

    def easier(i: int) -> bool:
        return _is_warm_up(stretches[main].span, lines[main], stretches[i].span, lines[i])

    first, last = 0, len(stretches) - 1
    while first < main and easier(first):
        first += 1
    while last > main and easier(last):
        last -= 1
    kept = Recorded((stretches[first],), stretches[first].span)
    for stretch in stretches[first + 1 : last + 1]:
        kept = kept.with_next(stretch)
    return kept, lines[first : last + 1]


def _is_warm_up(main: Span, race: Line, other: Span, edge: Line) -> bool:
    if main.metres < rules.RACE_LENGTH_RATIO * other.metres:
        return False
    if speed_of(main) < rules.RACE_SPEED_RATIO * speed_of(other):
        return False
    for one, two in ((race.powers, edge.powers), (race.hearts, edge.hearts)):
        harder, easier = one[one > 0], two[two > 0]
        if min(len(harder), len(easier)) >= rules.EFFORT_READINGS:
            return bool(harder.mean() >= rules.RACE_EFFORT_RATIO * easier.mean())
    return other.metres <= main.metres / 2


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
    if len(near) >= rules.EVENT_PICTURES:
        late = film.pictures.during(line.start, line.end, margin=rules.OFFICIAL_AROUND_S)
        captions = film.captions_of(tuple(fix.asset_id for fix in late))
        batched = in_a_batch([fix for fix in near if film.is_foreign(fix)])
        around = Around(near, captions, film.is_foreign, batched)
        event = event_of(line, around)
        checked = event is not None or around.were_prepared
    pictures = pictures_on(line, film.pictures, captions, event=event is not None, own=film.is_own)
    return replace(outing, pictures=pictures, event=event, event_checked=checked)


# --- What they are to the film ---


def _choose(
    outings: Sequence[_Outing], film: Film, history: History, left_out: Counter[NotUsed]
) -> tuple[Role, list[_Outing]]:
    if not film.is_trip:
        return Role.SINGLE_OUTING, _stood_out(outings, film, history, left_out)
    length = film.trip_days(day for outing in outings for day in outing.days)
    if journey := journey_days(_travel(outings), length):
        in_it = [outing for outing in outings if outing.day in journey]
        left_out[NotUsed.NOT_THE_JOURNEY] += len(outings) - len(in_it)
        return Role.CENTRE, in_it
    if length <= rules.EVENT_STAY_DAYS and any(o.event is not None for o in outings):
        events = [outing for outing in outings if outing.event is not None]
        left_out[NotUsed.OTHERS_STOOD_OUT] += len(outings) - len(events)
        return Role.CENTRE, events
    return Role.HIGHLIGHTS, _stood_out(outings, film, history, left_out)


def _travel(outings: Sequence[_Outing]) -> Iterable[DayTravel]:
    for day, group in groupby(outings, key=lambda o: o.day):
        spans = [outing.span for outing in group]
        metres = sum(span.metres for span in spans)
        yield DayTravel(day, metres, spans[0].origin, spans[-1].finish)


def _stood_out(
    outings: Sequence[_Outing], film: Film, history: History, left_out: Counter[NotUsed]
) -> list[_Outing]:
    """The one a film of one event is about. Of a longer film every event, and up to three
    outings in all: the best one that clears the bar, then those that stood out and add something
    to it. None is as good an answer as any."""
    stands = {id(outing): _standing(outing, film, history) for outing in outings}
    chosen: list[_Outing] = []
    for outing in sorted(outings, key=lambda o: _best_first(o, stands[id(o)])):
        stand, is_event = stands[id(outing)], outing.event is not None
        enough = stand.score >= rules.BAR or (
            bool(chosen) and _is_no_ordinary(outing, stand, outings)
        )
        if not (is_event or film.is_one_event or enough):
            left_out[_weakest(stand)] += 1
        elif not _adds_to(chosen, outing, film):
            left_out[NotUsed.OTHERS_STOOD_OUT] += 1
        else:
            chosen.append(outing)
    if film.is_trip:
        _add_strong_ones(chosen, outings, stands, left_out)
    return sorted(chosen, key=lambda o: o.line.start)


def _add_strong_ones(
    chosen: list[_Outing],
    outings: Sequence[_Outing],
    stands: dict[int, Standing],
    left_out: Counter[NotUsed],
) -> None:
    """Give the places left on a trip to outings that clear the bar by themselves, though one like
    them is in. Those that differ were served first, so this only ever adds."""
    for outing in sorted(outings, key=lambda o: _best_first(o, stands[id(o)])):
        if len(chosen) >= rules.STOOD_OUT_MOST:
            return
        taken = {day for other in chosen for day in other.days}
        if stands[id(outing)].score >= rules.BAR and not taken & set(outing.days):
            chosen.append(outing)
            left_out[NotUsed.OTHERS_STOOD_OUT] -= 1


def _is_no_ordinary(outing: _Outing, stand: Standing, outings: Sequence[_Outing]) -> bool:
    """Whether one more outing of a film was no getting around, however little of its day it took: a
    run never fills one, and few take pictures on it."""
    alike = sum(1 for other in outings if are_alike(outing.span, other.span))
    return min(stand.long, stand.new, 1 / alike) >= rules.ORDINARY


def _adds_to(chosen: Sequence[_Outing], outing: _Outing, film: Film) -> bool:
    """Whether the better ones leave room for this one: on another day, and unless it is an event,
    of another kind or in another landscape than each of them."""
    if any(film.is_one_event or set(outing.days) & set(better.days) for better in chosen):
        return False
    return outing.event is not None or (
        len(chosen) < rules.STOOD_OUT_MOST
        and not any(are_alike(outing.span, better.span) for better in chosen)
    )


def _best_first(outing: _Outing, standing: Standing) -> tuple[bool, float, float, str]:
    track = outing.used[0].track_id
    return (outing.event is None, -standing.score, -outing.span.metres, track)


def _standing(outing: _Outing, film: Film, history: History) -> Standing:
    taken = film.taken_on
    mine = count_on_the_way(outing.pictures)
    others = [count for day, count in taken.items() if day not in outing.days]
    return Standing(
        long=min(history.length_rank(outing.span), history.hours_rank(outing.span)),
        photographed=rank_among(mine, others),
        of_its_day=min(
            1.0, mine / max(1, sum(taken[day] for day in outing.days)), _hours(outing, film)
        ),
        new=1 / (1 + history.times_done(outing.span)),
    )


def _hours(outing: _Outing, film: Film) -> float:
    """The share of its days' waking hours it took, by the pictures of those days."""
    line = outing.line
    moments = [fix.taken for fix in film.pictures.fixes if _day_of(fix) in outing.days]
    day = max(line.end, *moments) - min(line.start, *moments)
    return line.seconds / max(day, 1.0)


def _weakest(standing: Standing) -> NotUsed:
    """What to say of an outing that didn't clear the bar: its weakest share."""
    reasons = {
        NotUsed.ORDINARY: standing.long,
        NotUsed.ROUTINE: standing.new,
        NotUsed.FEW_PICTURES: min(standing.photographed, standing.of_its_day),
    }
    return min(reasons, key=reasons.__getitem__)


# --- The result ---


def _routes(role: Role, chosen: Sequence[_Outing], film: Film, history: History) -> FilmRoutes:
    pieces = lay_out(track for outing in chosen for track in outing.used)
    days = []
    for day, group in groupby(chosen, key=lambda o: o.day):
        if drawn := tuple(piece for piece in pieces if piece.day == day):
            days.append(_route_day(day, list(group), drawn, film, history))
    if not days:
        return FilmRoutes()
    return FilmRoutes(role, _compared(days), one_event=film.is_one_event)


def _route_day(
    day: date,
    outings: Sequence[_Outing],
    pieces: tuple[RoutePiece, ...],
    film: Film,
    history: History,
) -> RouteDay:
    longest = max(outings, key=lambda o: o.span.metres)
    event = next((outing.event for outing in outings if outing.event is not None), None)
    days = tuple(sorted({day for outing in outings for day in outing.days}))
    pictures = _pictures_of_the_day(outings)
    taken = count_on_the_way(pictures)

    def shows(picture: RoutePicture) -> bool:
        return film.shown is None or picture.asset_id in film.shown

    return RouteDay(
        day=day,
        days=days,
        pieces=pieces,
        sport=longest.family,
        metres=sum(outing.span.metres for outing in outings),
        climb=added(*(outing.span.climb for outing in outings)),
        length_by=together(outing.span.length_by for outing in outings),
        timer=added(*(outing.span.timer for outing in outings)),
        special=tuple(_own_special(outings, longest, event, history)),
        event=event,
        event_checked=all(outing.event_checked for outing in outings),
        pictures_taken=taken,
        most_of_its_day=2 * taken > sum(film.taken_on[day] for day in days),
        pictures=most_telling_first(p for p in pictures if shows(p)),
        others=most_telling_first(p for p in pictures if not shows(p)),
    )


def _own_special(
    outings: Sequence[_Outing], longest: _Outing, event: Event | None, history: History
) -> Iterable[Special]:
    """What makes the day special by itself, against everything else this person recorded."""
    spans = [outing.span for outing in outings]
    if event is not None:
        yield Special.EVENT
    if history.is_long(longest.span):
        yield Special.LONG_FOR_THEM
    if any(history.is_high(span) for span in spans):
        yield Special.HIGH_FOR_THEM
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
    if not best[Special.HIGHEST].climb:
        del best[Special.HIGHEST]
    if not best[Special.MOST_PICTURES].pictures_taken:
        del best[Special.MOST_PICTURES]
    return tuple(
        replace(day, special=(*day.special, *(name for name, top in best.items() if top is day)))
        for day in days
    )
