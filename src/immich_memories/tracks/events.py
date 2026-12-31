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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from immich_memories.tracks import rules
from immich_memories.tracks.clocks import NEAR_M, PictureFix
from immich_memories.tracks.line import Line


class EventShot(StrEnum):
    """What a picture shows of an event."""

    MEDAL = "medal"
    FINISH = "finish"
    START_NUMBER = "start_number"
    START = "start"
    COURSE = "course"


# In this order: a runner with a medal at the finish shows the medal. A bare "bib" is a baby's.
_SHOWS = {
    EventShot.MEDAL: r"\bmedals?\b",
    EventShot.FINISH: r"\bfinish(?:ing)?[\s-]+(?:lines?|arch|area|banner|gate)\b|\bfinishers?\b",
    EventShot.START_NUMBER: (
        r"\b(?:rac(?:e|ing)|start(?:ing)?|numbered)[\s-]+(?:bibs?|numbers?)\b"
        r"|\bbibs?\s+(?:numbers?|with (?:a |the )?numbers?)\b|\bnumber bibs?\b"
    ),
    EventShot.START: r"\bstart(?:ing)?[\s-]+(?:lines?|arch|area|gate)\b",
    EventShot.COURSE: (
        r"\brac(?:es?|ers?)\b(?![\s-]+(?:cars?|horses?|games?|tracks?))"
        r"|\b(?:festival|parade|carnival|concert|competition|contest|tournament)s?\b"
    ),
}
_PATTERNS = {shot: re.compile(pattern, re.IGNORECASE) for shot, pattern in _SHOWS.items()}


class EventEvidence(StrEnum):
    """What says that it was an event."""

    CAPTIONS = "captions"
    PHOTOGRAPHERS = "photographers"


@dataclass(frozen=True)
class Event:
    """An event the pictures show."""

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


def event_kind(caption: str) -> str | None:
    """The caption's own word for an event, such as "race" or "festival"."""
    said = _PATTERNS[EventShot.COURSE].search(caption)
    return said.group().lower() if said else None


def event_of(line: Line, around: Around) -> Event | None:
    """The event, when enough of the pictures `around` the outing show one."""
    solid = [fix for fix in around.fixes if _is_solid(fix, line, around)]
    if _said(solid, line, around):
        return Event(EventEvidence.CAPTIONS)
    if _photographed(solid, line, around):
        return Event(EventEvidence.PHOTOGRAPHERS)
    return None


def _is_solid(fix: PictureFix, line: Line, around: Around) -> bool:
    """Whether its place or its time ties the picture to the outing; the place goes first."""
    if fix.position is not None:
        reach = NEAR_M if around.foreign(fix) else rules.OWN_REACH_M
        return float(line.metres_from(*fix.position).min()) <= reach
    return fix.camera is not None and fix.asset_id not in around.batched


def _said(solid: Sequence[PictureFix], line: Line, around: Around) -> bool:
    showing = [fix for fix in solid if event_shot(around.caption(fix)) is not None]
    return (
        len(showing) >= rules.EVENT_PICTURES
        and (
            len(showing) >= rules.EVENT_PICTURES_ALONE
            or len(showing) >= rules.EVENT_SHARE * len(around.fixes)
        )
        and _took_part(showing, line)
    )


def _took_part(showing: Sequence[PictureFix], line: Line) -> bool:
    """The film's person is in one of them, or they lie along the way: who only watched has them
    all from one spot."""
    if any(fix.with_person for fix in showing):
        return True
    along = line.along()
    done = np.interp([fix.taken for fix in showing], line.times, along)
    return float(np.ptp(done)) >= rules.EVENT_ALONG_SHARE * float(along[-1])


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
    """Not just of that day: the person is in it, or its caption speaks of an event."""
    return fix.with_person or event_shot(around.caption(fix)) is not None
