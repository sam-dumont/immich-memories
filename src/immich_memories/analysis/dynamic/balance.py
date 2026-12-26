"""Where the time of a film's groups comes from: the photos around them, then a longer film.

Only photos on their own change length, and only between the shortest and the longest the app
ever holds one. A video, a playing Live Photo, a shared screen and a shot with an effect of its
own keep theirs.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import MOST_EXTRA_SHARE, ROUNDING

__all__ = ["Room", "balanced"]

# Less than this isn't worth drawing a photo again for: nobody sees a tenth of a second.
_SMALLEST_CHANGE = 0.1


@dataclass(frozen=True, slots=True)
class Room:
    """The film time groups ask for, by the shot each starts with, past what their shots free.

    A negative number is time a group leaves. `saved` is what shortened shots leave, `inside`
    the shots that moved into a group and `fixed` the ones with an effect of their own.
    """

    cut: SettledCut
    asked: Mapping[str, float]
    saved: float
    inside: Mapping[str, str]
    fixed: Collection[str]

    @property
    def most_extra(self) -> float:
        """The seconds the film may run past its cut."""
        return self.cut.seconds * MOST_EXTRA_SHARE

    def can_change(self, shot: CutShot) -> bool:
        own = shot.asset_id not in self.inside and shot.asset_id not in self.fixed
        return own and not shot.moving and not shot.slot

    def can_give(self, shot: CutShot) -> float:
        room = shot.seconds - MIN_CARRIER_SECONDS if self.can_change(shot) else 0.0
        return room if room >= _SMALLEST_CHANGE else 0.0

    def can_take(self, shot: CutShot) -> float:
        return max(0.0, self.cut.longest_photo - shot.seconds) if self.can_change(shot) else 0.0

    @property
    def fits(self) -> bool:
        """Whether the film can pay for its groups at all."""
        given = sum(self.can_give(shot) for shot in self.cut.shots)
        return sum(self.asked.values()) - self.saved - given <= self.most_extra + ROUNDING

    def over(self, lengths: Mapping[str, float]) -> float:
        """The seconds the film runs past its cut with its photos at these lengths."""
        seconds = {shot.asset_id: shot.seconds for shot in self.cut.shots}
        changed = sum(length - seconds[key] for key, length in lengths.items())
        return sum(self.asked.values()) - self.saved + changed

    def holds(self, lengths: Mapping[str, float]) -> bool:
        """Whether these lengths are all allowed, and the film they make too."""
        shots = {shot.asset_id: shot for shot in self.cut.shots}
        for key, length in lengths.items():
            shot = shots.get(key)
            if shot is None or not math.isfinite(length) or not self.can_change(shot):
                return False
            change = length - shot.seconds
            if not -self.can_give(shot) - ROUNDING <= change <= self.can_take(shot) + ROUNDING:
                return False
        return self.over(lengths) <= self.most_extra + ROUNDING


def balanced(room: Room) -> dict[str, float]:
    """The new length of every photo that changes, by asset id.

    What one group leaves pays for another first. A group that needs more takes it from the
    photos nearest to it, then further out; what is still missing makes the film longer. Time
    nobody needs goes to the two photos beside the group that leaves it.
    """
    spare = room.saved + sum(-seconds for seconds in room.asked.values() if seconds < 0)
    changes: dict[str, float] = {}
    for group, seconds in room.asked.items():
        if seconds > 0:
            paid = min(seconds, spare)
            spare -= paid
            _take(room, group, seconds - paid, changes)
    for group, seconds in room.asked.items():
        if seconds < 0:
            spare -= _hand_out(room, group, min(-seconds, spare), changes)
    # Rounded down, so the thousandths never add up to more time than there is.
    return {
        shot.asset_id: math.floor((shot.seconds + changes[shot.asset_id]) * 1000) / 1000
        for shot in room.cut.shots
        if shot.asset_id in changes
    }


def _take(room: Room, group: str, seconds: float, changes: dict[str, float]) -> None:
    """Shorten the photos around a group, the nearest first, until it has these seconds."""
    for shot in _outwards(room, group):
        taken = min(seconds, room.can_give(shot) + changes.get(shot.asset_id, 0.0))
        if taken > 0:
            changes[shot.asset_id] = changes.get(shot.asset_id, 0.0) - taken
            seconds -= taken


def _hand_out(room: Room, group: str, seconds: float, changes: dict[str, float]) -> float:
    """Hold the two photos beside a group longer with these seconds; return what they took."""
    beside = [shot for shot in _outwards(room, group)[:2] if shot.asset_id not in changes]
    given = 0.0
    # The one with less room first, so the other can take what it couldn't.
    for number, shot in enumerate(sorted(beside, key=room.can_take)):
        change = min(room.can_take(shot), (seconds - given) / (len(beside) - number))
        if change >= _SMALLEST_CHANGE:
            changes[shot.asset_id] = change
            given += change
    return given


def _outwards(room: Room, group: str) -> list[CutShot]:
    """The shots outside a group, the nearest first."""
    shots = room.cut.shots
    held = [n for n, shot in enumerate(shots) if room.inside.get(shot.asset_id) == group]
    outside = [n for n in range(len(shots)) if n not in held]
    outside.sort(key=lambda n: held[0] - n if n < held[0] else n - held[-1])
    return [shots[n] for n in outside]
