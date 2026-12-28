"""Finds two videos of a film in which the same person walks on, from one day into another.

Only videos that follow each other in the film are looked at, of two scenes and forward in time.
Each condition stands for itself, and what can't be told is no join. From what is stored: it is the
same person, and it isn't one recording kept twice. Only those videos are read, on the processor,
and what is read is kept. Then at the cut itself: the ground goes by under them in both, the same way:
one movement, whatever a caption calls it. One turns into the other in full view, so they also have
to be alike in step, side and size.

The cut may be anywhere in both videos, starred or not, not only in the piece the film chose: each
stays in its place and as long as it was, and no sentence is cut.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any

import cv2
import numpy as np

from immich_memories.analysis.clips.ground_passing import walk_the_same_way
from immich_memories.analysis.clips.walk_readings import (
    WalkedVideo,
    WalkReading,
    WalkReadings,
    second_of,
)
from immich_memories.analysis.clips.walks import Meeting, meetings
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.finds import (
    Finder,
    FoundJoin,
    carried_on,
    goes_forward,
    time_passed,
    two_scenes,
)
from immich_memories.analysis.dynamic.moved_windows import Shown, moved_windows
from immich_memories.analysis.dynamic.shared_joins import may_join
from immich_memories.analysis.dynamic.walkers import one_recording
from immich_memories.api.models import Person
from immich_memories.processing.join_canvas import JOIN_RATE
from immich_memories.processing.join_carry_on import CARRY_ON_SPAN, packed_outline

__all__ = ["MovingVideo", "walks_on"]

logger = logging.getLogger(__name__)

_FRAMES = {"portrait": 9 / 16, "landscape": 16 / 9, "square": 1.0}
# A video fills the film's frame when its shape differs by less than this.
_SAME_SHAPE = 0.02
# How alike the outlines of their step have to be, 1 being the same.
_ALIKE = 0.70
# Thirtieths of a second the change needs the two people for, around the cut.
_NEEDED = (-30, 28)


@dataclass(frozen=True, slots=True)
class MovingVideo:
    """A video of the film: `window` is what the film shows of it. `person` is the one person it
    can be about."""

    asset: Any
    window: tuple[float, float]
    seconds: float
    spoken: tuple[tuple[float, float], ...] = ()
    person: Person | None = None

    @property
    def walked(self) -> WalkedVideo:
        return WalkedVideo(self.asset, self.window, self.seconds)

    @property
    def shown(self) -> Shown:
        return Shown(self.window, self.seconds, self.spoken)


def walks_on(film: FilmContext) -> Finder | None:
    """The finder for a film of this shape."""
    shape = _FRAMES.get(film.orientation or "")
    if shape is None:
        return None

    def find(cut: SettledCut) -> Iterator[FoundJoin]:
        if cut.walks is None:
            return
        pairs = list(_pairs(cut))
        if not pairs:
            return
        started = time.monotonic()
        found = [
            replace(join, passed=passed)
            for pair, passed in pairs
            if (join := _met(cut.walks, *pair, shape)) is not None
        ]
        logger.info(
            "Somebody may walk on between %d pair(s) of videos: %d of them fit (%.0f s)",
            len(pairs),
            len(found),
            time.monotonic() - started,
        )
        yield from found

    return find


def _pairs(
    cut: SettledCut,
) -> Iterator[tuple[tuple[MovingVideo, MovingVideo], tuple[float, int]]]:
    """The videos somebody may walk on between, and how much time that would show."""
    for before, after in pairwise(cut.shots):
        if not (before.moving and after.moving):
            continue
        if not may_join(cut, before, after) or not two_scenes(before, after):
            continue
        if not goes_forward(before, after):
            continue
        one, other = cut.video(before.asset_id), cut.video(after.asset_id)
        if one is not None and other is not None and _may_be_one_walk(one, other):
            yield (one, other), _passed(before, after, one.person)


def _passed(before: CutShot, after: CutShot, person: Person | None) -> tuple[float, int]:
    if before.own_date is None or after.own_date is None:
        return 0.0, 0
    born = None if person is None else person.birth_date
    return time_passed(before.own_date, after.own_date, () if born is None else (born.date(),))


def _may_be_one_walk(one: MovingVideo, other: MovingVideo) -> bool:
    if one.person is None or other.person is None or one.person.id != other.person.id:
        return False
    return not one_recording(one.asset.thumbhash, other.asset.thumbhash)


def _met(
    walks: WalkReadings, one: MovingVideo, other: MovingVideo, shape: float
) -> FoundJoin | None:
    """The join between these two at the best moment that has room in both."""
    before = walks(one.walked)
    if before is None or not _fills(before, shape):
        return None
    after = walks(other.walked)
    if after is None or not _fills(after, shape):
        return None
    shows = other.window[1] - other.window[0]
    joins = (
        _join((one, other), (before, after), met)
        for met in meetings(before.walk, after.walk, least=_ALIKE, shows=shows)
        if walk_the_same_way(before.ground.until(met.before), after.ground.since(met.after))
    )
    return next((join for join in joins if join is not None), None)


def _fills(reading: WalkReading, shape: float) -> bool:
    return abs(reading.aspect / shape - 1) < _SAME_SHAPE


def _join(
    videos: tuple[MovingVideo, MovingVideo],
    readings: tuple[WalkReading, WalkReading],
    met: Meeting,
) -> FoundJoin | None:
    one, other = videos
    at = tuple(
        reading.start + second
        for reading, second in zip(readings, (met.before, met.after), strict=True)
    )
    before, after = (frames / JOIN_RATE for frames in CARRY_ON_SPAN)
    windows = moved_windows(one.shown, other.shown, (at[0], at[1]), (before, after))
    if windows is None:
        return None
    first, last = _NEEDED
    marks: dict[str, Any] = {
        name: _walker(reading, second, first, last)
        for name, reading, second in zip(("before", "after"), readings, at, strict=True)
    }
    # What the drawing needs, as in `processing.join_carry_on`, and what the film shows of both.
    marks["zooms"] = [round(zoom, 3) for zoom in met.place.zooms]
    marks["spot"] = [round(side, 4) for side in met.place.spot]
    marks["windows"] = [[round(edge, 3) for edge in window] for window in windows]
    return carried_on(one.asset.id, other.asset.id, marks, met.worth)


def _walker(reading: WalkReading, at: float, first: int, last: int) -> dict[str, Any]:
    """Their boxes and outlines from `first` to `last`, in thirtieths of a second from `at`."""
    seen = [
        ((second_of(reading, n) - at) * 30, one.box, outline)
        for n, (one, outline) in enumerate(zip(reading.walk.seen, reading.outlines, strict=True))
        if one is not None and outline is not None
    ]
    when = np.array([row[0] for row in seen])
    every = np.arange(first - 8, last + 9)
    sides = [np.interp(every, when, side) for side in np.array([row[1] for row in seen]).T]
    # The model's boxes tremble a little from one picture to the next.
    smooth = cv2.GaussianBlur(np.stack(sides, 1), (1, 21), sigmaX=2.5, sigmaY=2.5)
    return {
        "boxes": [
            [int(k), *(round(float(side), 4) for side in box)]
            for k, box in zip(every, smooth, strict=True)
            if first <= k <= last and k % 2 == 0
        ],
        "outlines": [
            [round(k, 2), packed_outline(outline)]
            for k, _, outline in seen
            if first - 5 <= k <= last + 5
        ],
    }
