"""Whether an outing was an event, a race most often: the pictures say so, the distance names it.

Many training runs measure exactly ten kilometres, so distance proves nothing. The evidence is
one of two things. Either the captions around the outing describe one: numbers on shirts, start
and finish lines, medals (captions are always asked for in English, whatever language the app is
used in). Or somebody else took many pictures of it, as photographers at an event do, and the
film's person was recognised.

A caption only counts with a time from a camera or a place on the route behind it. Of the pictures
somebody else took, all have to be of the outing and six have to be tied to it that way: organisers
hand out some with neither. When in doubt the answer is no event: a missed one is
better than an invented one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from immich_memories.tracks import rules
from immich_memories.tracks.clocks import NEAR_M, PictureFix
from immich_memories.tracks.library import Span
from immich_memories.tracks.line import Line
from immich_memories.tracks.outings import family_of
from immich_memories.tracks.rules import SportFamily


class EventShot(StrEnum):
    """What a picture shows of an event."""

    MEDAL = "medal"
    FINISH = "finish"
    START_NUMBER = "start_number"
    START = "start"
    COURSE = "course"


class EventDistance(StrEnum):
    """The distances people know by name."""

    FIVE_KM = "5_km"
    TEN_KM = "10_km"
    TEN_MILES = "10_miles"
    TWENTY_KM = "20_km"
    HALF_MARATHON = "half_marathon"
    MARATHON = "marathon"


_METRES = {
    EventDistance.FIVE_KM: 5_000.0,
    EventDistance.TEN_KM: 10_000.0,
    EventDistance.TEN_MILES: 16_093.4,
    EventDistance.TWENTY_KM: 20_000.0,
    EventDistance.HALF_MARATHON: 21_097.5,
    EventDistance.MARATHON: 42_195.0,
}

# In this order: a runner with a medal at the finish shows the medal. A bare "bib" is a baby's.
_SHOWS = {
    EventShot.MEDAL: r"\bmedals?\b",
    EventShot.FINISH: r"\bfinish(?:ing)?[\s-]+(?:lines?|arch|area|banner|gate)\b|\bfinishers?\b",
    EventShot.START_NUMBER: (
        r"\b(?:race|racing|running|runner'?s?|start(?:ing)?|numbered|marathon)[\s-]+"
        r"(?:bibs?|numbers?)\b|\bbibs?\s+(?:numbers?|with (?:a |the )?numbers?)\b|\bnumber bibs?\b"
    ),
    EventShot.START: r"\bstart(?:ing)?[\s-]+(?:lines?|arch|area|gate)\b",
    EventShot.COURSE: (
        r"\b(?:half[\s-]+)?marathons?\b|\btriathlons?\b|\brac(?:es?|ers?)\b"
        r"(?![\s-]+(?:cars?|horses?|games?|tracks?))"
    ),
}
_PATTERNS = {shot: re.compile(pattern, re.IGNORECASE) for shot, pattern in _SHOWS.items()}
# Said of a stadium and of a cycling circuit, but of a car's as well.
_RACE_TRACK = re.compile(r"\brace[\s-]?tracks?\b", re.IGNORECASE)
_OUTING = re.compile(
    r"\b(?:runners?|joggers?|jogging|running(?!\s+(?:water|tap))|cyclists?|cycling|bicycles?"
    r"|bik(?:es?|ers?|ing))\b",
    re.IGNORECASE,
)


class EventEvidence(StrEnum):
    """What says that it was an event."""

    CAPTIONS = "captions"
    PHOTOGRAPHERS = "photographers"


@dataclass(frozen=True)
class Event:
    """An event the pictures show; `distance` is None when it has no well-known name."""

    distance: EventDistance | None
    evidence: EventEvidence


@dataclass(frozen=True)
class Around:
    """The pictures from the hours around an outing, and what is known of them."""

    fixes: Sequence[PictureFix]
    captions: Mapping[str, str]
    foreign: Callable[[PictureFix], bool]
    batched: set[str]

    def caption(self, fix: PictureFix) -> str:
        return self.captions.get(fix.asset_id, "")

    @property
    def were_prepared(self) -> bool:
        """Whether enough of them are described for "no event" to mean anything."""
        described = sum(1 for fix in self.fixes if self.caption(fix))
        return described >= rules.EVENT_PREPARED_SHARE * len(self.fixes)


def event_shot(caption: str) -> EventShot | None:
    """What the caption says of an event, None when it says nothing."""
    return next((shot for shot, said in _PATTERNS.items() if said.search(caption)), None)


def is_long_enough(span: Span) -> bool:
    """Whether it can be an event at all: a short ride past one is a spectator's."""
    return span.metres >= rules.EVENT_M.get(family_of(span), float("inf"))


def event_of(span: Span, line: Line, around: Around) -> Event | None:
    """The event, when enough of the pictures `around` the outing show one."""
    if not is_long_enough(span):
        return None
    solid = [fix for fix in around.fixes if _is_solid(fix, line, around)]
    if _said(solid, around):
        evidence = EventEvidence.CAPTIONS
    elif _photographed(solid, line, around):
        evidence = EventEvidence.PHOTOGRAPHERS
    else:
        return None
    is_run = family_of(span) is SportFamily.RUN
    return Event(_named(span.metres, _METRES.items()) if is_run else None, evidence)


def _is_solid(fix: PictureFix, line: Line, around: Around) -> bool:
    """Whether its place or its time ties the picture to the outing; the place goes first."""
    if fix.position is not None:
        reach = NEAR_M if around.foreign(fix) else rules.OWN_REACH_M
        return float(line.metres_from(*fix.position).min()) <= reach
    return fix.camera is not None and fix.asset_id not in around.batched


def _said(solid: Sequence[PictureFix], around: Around) -> bool:
    # Next to a race track is no race; the person on the outing makes it one more sign.
    on_track = any(fix.with_person for fix in solid)
    said = [around.caption(fix) for fix in solid]
    showing = sum(
        1 for c in said if event_shot(c) is not None or (on_track and _RACE_TRACK.search(c))
    )
    return showing >= rules.EVENT_PICTURES and (
        showing >= rules.EVENT_PICTURES_ALONE or showing >= rules.EVENT_SHARE * len(around.fixes)
    )


def _photographed(solid: Sequence[PictureFix], line: Line, around: Around) -> bool:
    """Many pictures of the outing by somebody else, and the film's person seen on it."""
    theirs = [fix for fix in around.fixes if around.foreign(fix) and _is_of_the_outing(fix, around)]
    tied = {fix.asset_id for fix in solid}
    if (
        len(theirs) < rules.EVENT_FOREIGN_PICTURES
        or sum(fix.asset_id in tied for fix in theirs) < rules.EVENT_FOREIGN_SOLID
    ):
        return False
    # A photographer's time can be off, so the person in one of those counts whenever it says.
    return any(fix.with_person for fix in theirs) or any(
        fix.with_person and line.start <= fix.taken <= line.end for fix in solid
    )


def _is_of_the_outing(fix: PictureFix, around: Around) -> bool:
    """Not just of that day: the person is in it, or its caption speaks of running or riding."""
    caption = around.caption(fix)
    return fix.with_person or bool(_OUTING.search(caption)) or event_shot(caption) is not None


def _named(metres: float, distances: Iterable[tuple[EventDistance, float]]) -> EventDistance | None:
    """The longest known distance the recording covers, when it isn't much longer than that."""
    covered = [(m, name) for name, m in distances if m * (1 - rules.EVENT_SHORT_BY) <= metres]
    if not covered:
        return None
    longest, name = max(covered)
    return name if metres <= longest * (1 + rules.EVENT_LONG_BY) else None
