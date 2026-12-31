"""Whether pictures were taken along a recording, and what to do when the clocks disagree.

A watch takes its time from the satellites; a camera takes it from whoever last set it. When no
picture sits where the recording was at that moment, the pictures' own positions say by how much
the clocks differ: several pictures taken along the line, in its order and at its pace, all give
the same difference. One spot can't tell, because a line passes it at one moment only.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from statistics import median

import numpy as np

from immich_memories.tracks.line import Line, metres_between

# A picture belongs to the line when it was taken this near to where the recording was within
# this long. Phones reuse a position for some minutes, and a line can miss a corner.
NEAR_M = 500.0
NEAR_S = 600.0
# A camera left on home time in the furthest time zone is 14 hours out.
MAX_CLOCK_DIFFERENCE_S = 14 * 3600.0
_AGREE_S = 300.0
_AGREEING_PICTURES = 3
_AGREEING_SHARE = 0.8
_AGREEING_SPREAD_M = 1000.0
_MOST_POINTS = 5000
_MOST_PICTURES = 400


@dataclass(frozen=True)
class PictureFix:
    """When a picture was taken, on which clock, and where and by which camera when it knows."""

    asset_id: str
    taken: float
    utc_offset: float = 0.0
    position: tuple[float, float] | None = field(default=None, repr=False)
    camera: str | None = None
    # Whether somebody the film is about was recognised in it.
    with_person: bool = False
    # Whether its zone is known, and with it the moment. A time alone may be that of an upload.
    zoned: bool = False

    @property
    def day(self) -> date:
        """The day it was taken, on its own clock."""
        return datetime.fromtimestamp(self.taken + self.utc_offset, UTC).date()


class Pictures:
    """A film's pictures in the order they were taken."""

    def __init__(self, fixes: Sequence[PictureFix]) -> None:
        self.fixes = sorted(fixes, key=lambda fix: fix.taken)
        self._times = [fix.taken for fix in self.fixes]
        self.placed = [fix for fix in self.fixes if fix.position is not None]

    def during(self, start: float, end: float, *, margin: float = NEAR_S) -> list[PictureFix]:
        first = bisect_left(self._times, start - margin)
        return self.fixes[first : bisect_right(self._times, end + margin)]

    def utc_offset_at(self, moment: float) -> float:
        """The clock on the wall then: the one the nearest picture was taken by."""
        if not self.fixes:
            return 0.0
        at = bisect_left(self._times, moment)
        around = self.fixes[max(0, at - 1) : at + 1]
        return min(around, key=lambda fix: abs(fix.taken - moment)).utc_offset


def pictures_along(line: Line, fixes: Sequence[PictureFix]) -> list[PictureFix]:
    """The pictures taken where the recording was at that moment."""
    return [fix for fix in fixes if _is_along(line, fix)]


def _is_along(line: Line, fix: PictureFix) -> bool:
    if fix.position is None or not line.start - NEAR_S <= fix.taken <= line.end + NEAR_S:
        return False
    first = int(np.searchsorted(line.times, fix.taken - NEAR_S))
    last = int(np.searchsorted(line.times, fix.taken + NEAR_S))
    # One point either side: a device that pauses by itself writes nothing during a long lunch.
    around = slice(max(0, first - 1), last + 1)
    return bool(
        (
            metres_between(line.latitudes[around], line.longitudes[around], *fix.position) <= NEAR_M
        ).any()
    )


def clock_difference(
    line: Line, pictures: Pictures, trusted: Callable[[PictureFix], bool]
) -> float | None:
    """Seconds to add to the recording to tell it on the pictures' clock; None when they can't say.

    Only `trusted` pictures are asked: a photographer's batch agrees on the wrong time.
    """
    candidates = [
        fix
        for fix in pictures.during(line.start, line.end, margin=MAX_CLOCK_DIFFERENCE_S)
        if fix.position is not None and trusted(fix)
    ]
    candidates = candidates[:: max(1, len(candidates) // _MOST_PICTURES)]
    if len(candidates) < _AGREEING_PICTURES:
        return None
    thin = line.part(slice(None, None, max(1, len(line) // _MOST_POINTS)))
    along = thin.along()
    # (difference, metres along the line, which picture), once per time the line passes it.
    votes = sorted(
        (fix.taken - float(thin.times[at]), float(along[at]), number)
        for number, fix in enumerate(candidates)
        if fix.position is not None
        for at in passes(thin, fix.position, NEAR_M)
        if abs(fix.taken - thin.times[at]) <= MAX_CLOCK_DIFFERENCE_S
    )
    agreeing = _largest_agreement(votes)
    voters = {number for _, _, number in votes}
    in_agreement = {number for _, _, number in agreeing}
    if len(in_agreement) < max(_AGREEING_PICTURES, _AGREEING_SHARE * len(voters)):
        return None
    places = [metres for _, metres, _ in agreeing]
    if max(places) - min(places) < _AGREEING_SPREAD_M:
        return None
    return median(difference for difference, _, _ in agreeing)


def passes(line: Line, position: tuple[float, float], within: float) -> list[int]:
    """The point nearest to a position, each time the line comes by."""
    distances = line.metres_from(*position)
    near = np.flatnonzero(distances <= within)
    if not len(near):
        return []
    visits = np.split(near, np.flatnonzero(np.diff(line.times[near]) > _AGREE_S) + 1)
    return [int(visit[np.argmin(distances[visit])]) for visit in visits]


def _largest_agreement(
    votes: list[tuple[float, float, int]],
) -> list[tuple[float, float, int]]:
    """The run of differences within `_AGREE_S` that the most pictures share."""
    best: list[tuple[float, float, int]] = []
    most = first = 0
    for last, vote in enumerate(votes):
        while vote[0] - votes[first][0] > _AGREE_S:
            first += 1
        pictures = len({number for _, _, number in votes[first : last + 1]})
        if pictures > most:
            most, best = pictures, votes[first : last + 1]
    return best
