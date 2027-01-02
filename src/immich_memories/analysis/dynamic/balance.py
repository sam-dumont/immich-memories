"""Where the time of a film's units comes from, and where the time they leave goes.

Only photos on their own change length, and only between the shortest and the longest the app
ever holds one. A Live Photo that plays without speech may end a little earlier, never later. A
video, a shared screen and a shot with an effect of its own keep their length. The film stays
between `LEAST_SHARE` of its cut and `MOST_EXTRA_SHARE` past it, or what one group needs when that
is more and no more than `MOST_EXTRA_WITH_MAP`: a short film has room for one and doesn't fill up. For its
passages a film may get as much longer, and a short one `MOST_SECONDS_FOR_A_MAP` more when that is
enough for one map.
Effects show more pictures, so the film pays for them first and its photos only for what is
missing. A film somebody asked a length for doesn't grow (`SettledCut.may_grow`): it has the
seconds its cut was allowed and didn't use, and its photos.
An outing can use its own allowance for the map without shortening any shot.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass

from immich_memories.analysis.clips.budget import (
    MIN_CARRIER_SECONDS,
    NOMINAL_STILL_SECONDS,
)
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import (
    LEAST_SHARE,
    MAPS_SHARE,
    MOST_EXTRA_SHARE,
    MOST_EXTRA_WITH_MAP,
    MOST_SECONDS_FOR_A_MAP,
    ROUNDING,
)
from immich_memories.shot_lengths import MIN_MOTION_SECONDS

__all__ = ["Ask", "Room", "balanced"]

# Less than this isn't worth drawing a photo again for: nobody sees a tenth of a second.
_SMALLEST_CHANGE = 0.1
# Lengths are kept in whole thousandths, rounded down.
_THOUSANDTH = 0.001
# How much earlier a Live Photo may end: the time a photo of the usual length can give.
_ENDS_EARLIER = NOMINAL_STILL_SECONDS - MIN_CARRIER_SECONDS


@dataclass(frozen=True, slots=True)
class Ask:
    """The film time one unit asks for past what its shots free; negative when it leaves some.

    `most` is the same at the longest the unit may get. It stands on the shots from `start` up
    to `end`, or between two shots when they are the same. `least` is the same at the shortest
    it may be, and `whole_map` is what the map of a whole route takes at its shortest.
    `about` is the allowance for a film about its outings.
    """

    seconds: float
    most: float
    start: int
    end: int
    passage: bool = False
    least: float = 0.0
    whole_map: float = 0.0
    about: float = 0.0
    # A video breaking a run of photos may borrow only from that run.
    photo_run: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Room:
    """What the units ask of a film, and what its photos can give or take.

    `kept` are the shots whose length is settled: the ones inside a unit, and the ones with an
    effect of their own.
    """

    cut: SettledCut
    asked: Mapping[str, Ask]
    kept: Collection[str]

    @property
    def most_extra(self) -> float:
        """The seconds the film may run past its cut."""
        available = self.cut.unused_seconds + self.cut.may_grow
        if self.about_outing:
            return min(available, max(ask.about for ask in self.asked.values()))
        groups = (ask.least for ask in self.asked.values() if not ask.passage)
        for_one = (least for least in groups if least <= self.cut.seconds * MOST_EXTRA_WITH_MAP)
        most = max(self.cut.seconds * MOST_EXTRA_SHARE, *for_one, 0.0)
        # What goes past that is there for the passages alone.
        most += min(max(0.0, self._most_with_a_map - most), self._passages_want)
        return min(most, available)

    @property
    def _most_with_a_map(self) -> float:
        share = self.cut.seconds * MOST_EXTRA_WITH_MAP
        whole_map = max((ask.whole_map for ask in self.asked.values()), default=0.0)
        return max(share, min(share + MOST_SECONDS_FOR_A_MAP, whole_map))

    @property
    def about_outing(self) -> bool:
        """Whether the film is about the outing on its map: no shot then gives time for it."""
        return any(ask.about > 0 for ask in self.asked.values())

    @property
    def _passages_want(self) -> float:
        return sum(max(0.0, ask.seconds) for ask in self.asked.values() if ask.passage)

    def can_change(self, shot: CutShot) -> bool:
        still = not shot.moving or shot.can_stand
        return shot.asset_id not in self.kept and still and not shot.slot

    def can_give(self, shot: CutShot) -> float:
        if self.about_outing:
            return 0.0
        least = self.cut.shortest_photo
        if shot.moving:
            least = max(MIN_MOTION_SECONDS, shot.seconds - _ENDS_EARLIER)
        room = shot.seconds - least if self.can_change(shot) else 0.0
        return room if room >= _SMALLEST_CHANGE else 0.0

    def can_take(self, shot: CutShot) -> float:
        held = self.can_change(shot) and not shot.moving
        room = self.cut.longest_photo - shot.seconds if held else 0.0
        return room if room >= _SMALLEST_CHANGE else 0.0

    @property
    def pays(self) -> bool:
        """Whether the film can pay for its units at the length they have now."""
        given = sum(self.can_give(shot) for shot in self.cut.shots)
        wanted = sum(ask.seconds for ask in self.asked.values())
        extra = self.most_extra
        # The photos can give time to a map, so counting all of them at full length
        # would give the map more than its share of the finished film.
        maps = sum(ask.seconds for ask in self.asked.values() if ask.whole_map)
        length = self.cut.seconds + min(extra, wanted)
        if not self.about_outing and maps > length * MAPS_SHARE + ROUNDING:
            return False
        if wanted - given > extra + ROUNDING:
            return False
        if not any(ask.photo_run for ask in self.asked.values()):
            return True
        return all(
            not self.cut.may_grow
            and seconds <= sum(self.can_give(shot) for shot in _outwards(self, ask)) + ROUNDING
            for ask, seconds in _from_photos(self)
            if ask.photo_run
        )

    @property
    def stays_full(self) -> bool:
        """Whether the film stays long enough once its units have all they may get."""
        taken = sum(self.can_take(shot) for shot in self.cut.shots)
        filled = sum(ask.most for ask in self.asked.values()) + taken
        return filled >= self._most_missing - ROUNDING

    @property
    def _most_missing(self) -> float:
        return self.cut.seconds * (LEAST_SHARE - 1)

    def over(self, lengths: Mapping[str, float]) -> float:
        """The seconds the film runs past its cut with its photos at these lengths."""
        seconds = {shot.asset_id: shot.seconds for shot in self.cut.shots}
        changed = sum(length - seconds[key] for key, length in lengths.items())
        return sum(ask.seconds for ask in self.asked.values()) + changed

    def holds(self, lengths: Mapping[str, float]) -> bool:
        """Whether these lengths are all allowed, and the film they make too."""
        shots = {shot.asset_id: shot for shot in self.cut.shots}
        for key, length in lengths.items():
            shot = shots.get(key)
            if shot is None or not math.isfinite(length) or not self.can_change(shot):
                return False
            change = length - shot.seconds
            least = -self.can_give(shot) - _THOUSANDTH
            if not least - ROUNDING <= change <= self.can_take(shot) + ROUNDING:
                return False
        over = self.over(lengths)
        # A last tenth nobody took, and the thousandths rounded off each photo.
        unspent = _SMALLEST_CHANGE + len(shots) * _THOUSANDTH
        return self._most_missing - unspent <= over <= self.most_extra + ROUNDING


def _from_photos(room: Room) -> Iterator[tuple[Ask, float]]:
    """Reserve time for the runs first. Other units can borrow from any photo."""
    free = room.most_extra + sum(-ask.seconds for ask in room.asked.values() if ask.seconds < 0)
    for ask in sorted(room.asked.values(), key=lambda row: not row.photo_run):
        if ask.seconds > 0:
            paid = min(ask.seconds, free)
            free -= paid
            if ask.seconds > paid:
                yield ask, ask.seconds - paid


def balanced(room: Room, lasts: float | None = None) -> dict[str, float]:
    """The new length of every photo that changes, by asset id.

    What one unit leaves pays for another, and then the film gets longer. A unit that needs more
    than it may takes it from the photos nearest to it, then further out. Time nobody needs goes to the shortest photos of the
    whole film, so none drags beside the others. So does what the film is shorter than `lasts`,
    the seconds past its cut it was planned to run. In a film about an outing nobody takes over what
    a unit left: it is longer than its cut as it is.
    """
    changes: dict[str, float] = {}
    for ask, seconds in _from_photos(room):
        _take(room, ask, seconds, changes)
    if not room.about_outing:
        spare = -sum(ask.seconds for ask in room.asked.values())
        _hand_out(room, spare, changes)
    if lasts is not None:
        runs = sum(ask.seconds for ask in room.asked.values()) + sum(changes.values())
        _hand_out(room, min(lasts, room.most_extra) - runs, changes)
    # Rounded down, so the thousandths never add up to more time than there is.
    return {
        shot.asset_id: math.floor((shot.seconds + changes[shot.asset_id]) * 1000) / 1000
        for shot in room.cut.shots
        if shot.asset_id in changes
    }


def _take(room: Room, ask: Ask, seconds: float, changes: dict[str, float]) -> None:
    """Shorten the photos around a unit, the nearest first, until it has these seconds."""
    for shot in _outwards(room, ask):
        taken = min(seconds, room.can_give(shot) + changes.get(shot.asset_id, 0.0))
        if taken > 0:
            changes[shot.asset_id] = changes.get(shot.asset_id, 0.0) - taken
            seconds -= taken


def _hand_out(room: Room, seconds: float, changes: dict[str, float]) -> None:
    """Hold the film's shortest photos longer, all up to one length, with these seconds."""
    lengths = {
        shot.asset_id: shot.seconds + changes.get(shot.asset_id, 0.0)
        for shot in room.cut.shots
        if room.can_take(shot) - changes.get(shot.asset_id, 0.0) >= _SMALLEST_CHANGE
    }
    while lengths and seconds >= _SMALLEST_CHANGE:
        level = _level(list(lengths.values()), seconds, room.cut.longest_photo)
        # A photo this close to the level already is left alone, and the others share its part.
        close = [key for key, length in lengths.items() if level - length < _SMALLEST_CHANGE]
        if not close:
            for key, length in lengths.items():
                changes[key] = changes.get(key, 0.0) + level - length
            return
        longest = max(close, key=lambda key: lengths[key])
        del lengths[longest]


def _level(lengths: list[float], seconds: float, most: float) -> float:
    """The length the shortest of these reach together when they share so many seconds."""
    lengths.sort()
    for count in range(1, len(lengths) + 1):
        level = (sum(lengths[:count]) + seconds) / count
        if count == len(lengths) or level <= lengths[count]:
            return min(level, most)
    return most


def _outwards(room: Room, ask: Ask) -> list[CutShot]:
    """The shots outside a unit, the nearest first."""
    shots = room.cut.shots
    outside = [n for n in range(len(shots)) if not ask.start <= n < ask.end]
    if ask.photo_run:
        outside = [n for n in outside if shots[n].asset_id in ask.photo_run]
    outside.sort(key=lambda n: ask.start - n if n < ask.start else n - ask.end + 1)
    return [shots[n] for n in outside]
