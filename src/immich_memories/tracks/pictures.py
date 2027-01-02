"""Where along a day's route each picture was taken, how sure that is, and why.

A picture is tied to a route by the time a camera gave it or by its place on the route, and one
that has neither stays off: it is in the film like any other, with no point on the map.

A household's camera has the time right. A photographer's pictures often don't: they carry the
time of an export, one minute for a hundred of them, or the wrong time zone, and somebody in the
middle of the course seems photographed hours after the finish. Those go by where they were
taken. A picture received in a chat names no camera, and its time is when it was received.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import chain

import numpy as np

from immich_memories.tracks import rules
from immich_memories.tracks.clocks import PictureFix, Pictures, passes, pictures_along
from immich_memories.tracks.events import EventShot, event_shot
from immich_memories.tracks.line import Line, metres_between


class When(StrEnum):
    """Whether a picture was taken on the way, or just before or after it."""

    BEFORE = "before"
    ON_THE_WAY = "on_the_way"
    AFTER = "after"


class Confidence(StrEnum):
    """How far to trust a picture's place on the route."""

    SURE = "sure"
    LIKELY = "likely"


class PlacedBy(StrEnum):
    """What a picture's place on the route rests on."""

    TIME_AND_PLACE = "time_and_place"
    TIME_AND_ZONE = "time_and_zone"
    TIME = "time"
    PLACE = "place"
    PLACE_AND_CAPTION = "place_and_caption"


@dataclass(frozen=True)
class RoutePicture:
    """One picture of the film tied to the route.

    `share` is how much of the way was done and `at` the moment the route was there. `taken` is
    what the picture itself says, which can be hours away from `at`.
    """

    asset_id: str
    taken: float
    when: When
    share: float
    at: float
    confidence: Confidence
    placed_by: PlacedBy
    shows: EventShot | None = None
    with_person: bool = False


# What tells an event best, after the person the film is about.
_TELLING = (EventShot.START, EventShot.START_NUMBER, EventShot.FINISH, EventShot.MEDAL)

_Place = tuple[Confidence, PlacedBy, When, float]


def most_telling_first(pictures: Iterable[RoutePicture]) -> tuple[RoutePicture, ...]:
    """The pictures to show first: the film's person, then the moments only an event has."""

    def rank(picture: RoutePicture) -> tuple[bool, int, float, str]:
        shows = _TELLING.index(picture.shows) if picture.shows in _TELLING else len(_TELLING)
        return (not picture.with_person, shows, picture.at, picture.asset_id)

    return tuple(sorted(pictures, key=rank))


def count_on_the_way(pictures: Iterable[RoutePicture]) -> int:
    """How many were taken between the start and the end."""
    return sum(1 for picture in pictures if picture.when is When.ON_THE_WAY)


def pictures_on(
    line: Line,
    pictures: Pictures,
    captions: Mapping[str, str],
    *,
    event: bool,
    own: Callable[[PictureFix], bool],
) -> tuple[RoutePicture, ...]:
    """The pictures tied to the route, in its order; an event with the hours around it."""
    near = pictures.during(line.start, line.end, margin=rules.EVENT_AROUND_S if event else 0.0)
    timed = [fix for fix in near if own(fix)]
    # An export's time can be hours late, and so can that of a picture that names no camera; its
    # place still says where it was.
    late = rules.OFFICIAL_AROUND_S if event else 0.0
    theirs = [fix for fix in pictures.during(line.start, line.end, margin=late) if not own(fix)]
    shows = {fix.asset_id: event_shot(captions.get(fix.asset_id, "")) for fix in (*timed, *theirs)}
    route = _Route(line)
    found = [
        RoutePicture(
            asset_id=fix.asset_id,
            taken=fix.taken,
            when=when,
            share=route.share_at(at),
            at=at,
            confidence=confidence,
            placed_by=placed_by,
            shows=shows[fix.asset_id] if event else None,
            with_person=fix.with_person,
        )
        for fix, (confidence, placed_by, when, at) in chain(
            _own(line, timed), _theirs(route, theirs, shows)
        )
    ]
    return tuple(sorted(found, key=lambda p: (p.at, p.taken, p.asset_id)))


class _Route:
    """A line, and how much of the way was done at each moment."""

    def __init__(self, line: Line) -> None:
        self.line = line
        along = line.along()
        self._metres = max(float(along[-1]), 1.0)
        self._shares = along / self._metres

    def share_at(self, moment: float) -> float:
        return round(float(np.interp(moment, self.line.times, self._shares)), 4)

    def is_near_start(self, moment: float) -> bool:
        return self.share_at(moment) * self._metres <= rules.EVENT_ENDS_M

    def is_near_finish(self, moment: float) -> bool:
        return (1 - self.share_at(moment)) * self._metres <= rules.EVENT_ENDS_M


def _own(line: Line, fixes: Sequence[PictureFix]) -> Iterable[tuple[PictureFix, _Place]]:
    """By time; one that knows its place has to have been where the recording was then."""
    confirmed = {fix.asset_id for fix in pictures_along(line, fixes)}
    if not confirmed and any(fix.position for fix in fixes):
        # Every place says that these cameras were somewhere else, or on another clock.
        return
    for fix in fixes:
        # Before the start and after the finish people are nearby, not on the line.
        if fix.taken < line.start:
            yield fix, (Confidence.SURE, PlacedBy.TIME, When.BEFORE, line.start)
        elif fix.taken > line.end:
            yield fix, (Confidence.SURE, PlacedBy.TIME, When.AFTER, line.end)
        elif fix.asset_id in confirmed:
            yield fix, (Confidence.SURE, PlacedBy.TIME_AND_PLACE, When.ON_THE_WAY, fix.taken)
        elif fix.position is None:
            by = PlacedBy.TIME_AND_ZONE if fix.zoned else PlacedBy.TIME
            yield fix, (Confidence.LIKELY, by, When.ON_THE_WAY, fix.taken)


def _theirs(
    route: _Route, fixes: Sequence[PictureFix], shows: Mapping[str, EventShot | None]
) -> Iterable[tuple[PictureFix, _Place]]:
    """By time and place when they agree, by place when they don't, and by a time alone only when
    its zone is known."""
    line = route.line
    batched = in_a_batch(fixes)
    agreeing = {fix.asset_id for fix in pictures_along(line, fixes)} - batched
    for fix in fixes:
        if fix.position is None:
            # Another camera of the household may have been at home.
            known = fix.zoned and fix.camera is None and fix.asset_id not in batched
            if known and line.start <= fix.taken <= line.end:
                yield fix, (Confidence.LIKELY, PlacedBy.TIME_AND_ZONE, When.ON_THE_WAY, fix.taken)
            continue
        if fix.asset_id in agreeing and line.start <= fix.taken <= line.end:
            # A tool may have written the place from the time, so this is no second proof.
            yield fix, (Confidence.LIKELY, PlacedBy.TIME_AND_PLACE, When.ON_THE_WAY, fix.taken)
        elif place := _by_place(route, fix.position, shows[fix.asset_id]):
            yield fix, place


def _by_place(
    route: _Route, position: tuple[float, float], shows: EventShot | None
) -> _Place | None:
    """Where the route was when it came by; None when it did so twice, or never."""
    line = route.line
    moments = [float(line.times[at]) for at in passes(line, position, rules.OFFICIAL_NEAR_M)]
    if not moments:
        return None
    first, last = moments[0], moments[-1]
    if shows is EventShot.MEDAL:
        # Nobody has the medal on the course.
        after = (Confidence.LIKELY, PlacedBy.PLACE_AND_CAPTION, When.AFTER, line.end)
        return after if route.is_near_finish(last) else None
    if len(moments) == 1:
        return (Confidence.LIKELY, PlacedBy.PLACE, When.ON_THE_WAY, first)
    # A start and a finish in one place: what the picture shows tells them apart.
    if shows is EventShot.START and route.is_near_start(first):
        return (Confidence.LIKELY, PlacedBy.PLACE_AND_CAPTION, When.ON_THE_WAY, first)
    if shows is EventShot.FINISH and route.is_near_finish(last):
        return (Confidence.LIKELY, PlacedBy.PLACE_AND_CAPTION, When.ON_THE_WAY, last)
    return None


def in_a_batch(fixes: Sequence[PictureFix]) -> set[str]:
    """Pictures of one minute that can't all be of that minute: too many, or too far apart."""
    minutes: defaultdict[int, list[PictureFix]] = defaultdict(list)
    for fix in fixes:
        minutes[int(fix.taken // 60)].append(fix)
    batched: set[str] = set()
    for same in minutes.values():
        if len(same) > rules.ONE_MINUTE_PICTURES or _spread(same) > rules.ONE_MINUTE_M:
            batched |= {fix.asset_id for fix in same}
    return batched


def _spread(fixes: Sequence[PictureFix]) -> float:
    placed = [fix.position for fix in fixes if fix.position is not None]
    if not placed:
        return 0.0
    latitudes, longitudes = np.array(placed, dtype=float).T
    return float(metres_between(latitudes, longitudes, latitudes[0], longitudes[0]).max())


def is_placed(picture: RoutePicture) -> bool:
    """Whether its place is beyond doubt: a clock that is known to be right, or a position on the
    route itself. A time nothing confirms isn't."""
    return picture.confidence == "sure" or picture.placed_by != "time"
