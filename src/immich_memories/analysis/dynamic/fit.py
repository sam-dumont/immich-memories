"""Whether a plan's units fit the cut they lie over: the one check, at planning and at render.

A unit that doesn't fit is left out alone and its shots play as the cut has them. What comes
out is the whole film: every shot of the cut once, as a shot or inside a unit, in the cut's
order, at most `MOST_EXTRA_SHARE` longer than the cut.

A group lasts as long as its pictures need. Every group is first let in at the least it can be
looked at with, then all of them grow a beat at a time towards their comfortable length. The
time comes from the shots that moved in, then from the photos around (`balance`), then from the
few percent the film may grow.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS, MIN_MOTION_SECONDS
from immich_memories.analysis.dynamic.balance import Room, balanced
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import ROUNDING, planned_seconds
from immich_memories.analysis.dynamic.units import GROUP, JOIN, RUN, SHOT, Need, Picture, Unit

__all__ = ["FittedFilm", "OnScreen", "fit_units"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OnScreen:
    """A unit in the film: the shots of the cut it stands for, and its planned seconds.

    A join stands for none and takes none. `least` is the shortest it may be made.
    """

    unit: Unit
    shots: tuple[str, ...]
    seconds: float
    least: float = 0.0


@dataclass(frozen=True, slots=True)
class FittedFilm:
    """The whole film in order, plain shots included.

    `lengths` are the photos on their own that change length, `extra` the seconds the film runs
    past the cut (negative when it is shorter), `most_extra` the most it may, and `left_out`
    how many units didn't fit.
    """

    sequence: tuple[OnScreen, ...]
    lengths: Mapping[str, float] = field(default_factory=dict)
    extra: float = 0.0
    most_extra: float = 0.0
    left_out: int = 0

    @property
    def effects(self) -> tuple[OnScreen, ...]:
        """The units that are more than a plain shot, in the film's order."""
        return tuple(row for row in self.sequence if not _plain(row.unit))


class _Taken(ValueError):
    """The shots are already in another unit: the maker's second choice for them, not a fault."""


def _plain(unit: Unit) -> bool:
    return unit == _plain_shot(unit.pictures[0].asset_id)


def _plain_shot(asset_id: str) -> Unit:
    return Unit(SHOT, (Picture(asset_id),))


@dataclass(slots=True)
class _Group:
    unit: Unit
    need: Need
    freed: float
    beats: float
    most: float


class _Fit:
    """The units accepted so far, by the shot each one starts or follows."""

    def __init__(self, cut: SettledCut, beat_seconds: float, departed: Collection[str]) -> None:
        self.cut, self.beat, self.departed = cut, beat_seconds, departed
        self.position = {shot.asset_id: n for n, shot in enumerate(cut.shots)}
        self.groups: dict[str, _Group] = {}
        self.shots: dict[str, OnScreen] = {}
        self.joins: dict[str, OnScreen] = {}
        self.inside: dict[str, str] = {}
        self.extra: set[str] = set()

    def shot(self, asset_id: str) -> CutShot:
        if asset_id not in self.position:
            raise ValueError("A unit names a shot that isn't in the cut")
        return self.cut.shots[self.position[asset_id]]

    def room(self) -> Room:
        """What the units accepted so far ask of the film, and what the photos can give."""
        asked = {
            key: planned_seconds(group.beats, self.beat) - group.freed
            for key, group in self.groups.items()
        }
        saved = sum(self.shot(key).seconds - row.seconds for key, row in self.shots.items())
        return Room(self.cut, asked, saved, self.inside, self.shots.keys())

    def add_group(self, unit: Unit) -> None:
        if unit.seconds is not None or unit.speed is not None:
            raise ValueError("A group's length is counted in beats")
        whole = _need(unit)
        _check_moments(unit, whole)
        unit = self._with_what_is_left(unit)
        self._check_pictures(unit)
        need = _need(unit)
        # A stored length was settled for all the pictures; with fewer the need decides again.
        most = need.comfortable
        if unit.beats is not None and need is whole:
            most = min(most, max(need.least, unit.beats))
        key = unit.chosen[0]
        self.groups[key] = _Group(unit, need, self.cut.freed_seconds(unit.chosen), need.least, most)
        self.inside.update(dict.fromkeys(unit.chosen, key))
        if not self.room().fits:
            del self.groups[key]
            for asset_id in unit.chosen:
                del self.inside[asset_id]
            raise ValueError("The film has no time for the least this group needs")
        self.extra.update(unit.extra)

    def _check_pictures(self, unit: Unit) -> None:
        names = [*unit.chosen, *unit.extra]
        if not unit.chosen or len(set(names)) != len(names):
            raise ValueError("A group shows a picture twice, or none of the cut")
        for asset_id in unit.chosen:
            self.shot(asset_id)
        if (self.inside.keys() | self.shots.keys()) & set(unit.chosen):
            raise _Taken("Another unit already has one of these shots")
        if list(unit.chosen) != sorted(unit.chosen, key=self.position.__getitem__):
            raise ValueError("A group shows its shots out of the film's order")
        if {self.cut.shots[0].asset_id, self.cut.shots[-1].asset_id} & set(unit.chosen):
            raise ValueError("The title plays the film's first shot and the ending its last")
        if self.extra & set(unit.extra):
            raise _Taken("Another unit already has one of these pictures")
        if self.position.keys() & set(unit.extra):
            raise ValueError("An extra picture is already in the film")

    def _with_what_is_left(self, unit: Unit) -> Unit:
        """The unit without the shots preparation lost and the extra pictures it can't have."""
        missing = {key for key in unit.chosen if key not in self.position}
        if not missing <= set(self.departed):
            raise ValueError("A group misses one of its shots")
        missing |= set(unit.extra) & set(self.departed)
        left = tuple(row for row in unit.pictures if row.asset_id not in missing)
        return replace(unit, pictures=left) if missing else unit

    def add_shot(self, unit: Unit) -> None:
        if len(unit.pictures) != 1 or len(unit.chosen) != 1:
            raise ValueError("A shot is one picture of the cut")
        if unit.beats is not None or unit.needs or unit.leaves is not None:
            raise ValueError("A shot's length is in seconds")
        shot = self.shot(unit.chosen[0])
        if shot.asset_id in self.inside or shot.asset_id in self.shots:
            raise _Taken("Another unit already has this shot")
        if shot.slot:
            raise ValueError("The shot shares its screen with another one")
        seconds, shortest = _shot_seconds(unit, shot)
        self.shots[shot.asset_id] = OnScreen(unit, (shot.asset_id,), seconds, shortest)
        if not self.room().fits:
            # A photo with an effect of its own can't lend its time to a group any more.
            del self.shots[shot.asset_id]
            raise ValueError("The film's groups need this shot's time")

    def add_join(self, unit: Unit) -> None:
        timed = (unit.beats, unit.seconds, unit.speed, unit.leaves)
        if any(value is not None for value in timed) or unit.needs:
            raise ValueError("A join takes no time")
        if len(unit.pictures) != 2 or len(unit.chosen) != 2:
            raise ValueError("A join has the shot before it and the shot after it")
        before, after = (self.shot(asset_id) for asset_id in unit.chosen)
        if self.position[after.asset_id] != self.position[before.asset_id] + 1:
            raise ValueError("A join's shots don't follow each other")
        same_group = self.inside.get(before.asset_id, "") == self.inside.get(after.asset_id)
        if same_group or (before.slot and before.slot == after.slot):
            raise ValueError("A join falls inside a group or a shared screen")
        if before.asset_id in self.joins:
            raise _Taken("Another unit already joins these shots")
        self.joins[before.asset_id] = OnScreen(unit, (), 0.0)

    def grow(self) -> None:
        """Give every group a beat more in turn, up to its comfortable length."""
        growing = list(self.groups.values())
        while growing:
            still = []
            for group in growing:
                was = group.beats
                group.beats = min(group.most, was + 1)
                if group.beats > was and self.room().fits:
                    still.append(group)
                else:
                    group.beats = was
            growing = still

    def sequence(self) -> tuple[OnScreen, ...]:
        film: list[OnScreen] = []
        for shot in self.cut.shots:
            key = shot.asset_id
            if group := self.groups.get(key):
                film.append(
                    OnScreen(
                        replace(group.unit, beats=group.beats),
                        group.unit.chosen,
                        planned_seconds(group.beats, self.beat),
                        planned_seconds(group.need.least, self.beat),
                    )
                )
            elif key not in self.inside:
                plain = OnScreen(_plain_shot(key), (key,), shot.seconds)
                film.append(self.shots.get(key, plain))
            if key in self.joins:
                film.append(self.joins[key])
        return tuple(film)


def _shot_seconds(unit: Unit, shot: CutShot) -> tuple[float, float]:
    """How long the unit shows its shot, and the shortest it may be made."""
    seconds = shot.seconds if unit.seconds is None else unit.seconds
    speed = 1.0 if unit.speed is None else unit.speed
    shortest = min(shot.seconds, MIN_MOTION_SECONDS if shot.moving else MIN_CARRIER_SECONDS)
    if not shortest - ROUNDING <= seconds <= shot.seconds + ROUNDING:
        raise ValueError("A shot lasts longer than the cut gave it, or too short to see")
    if not math.isfinite(speed) or speed <= 0 or (speed != 1 and not shot.moving):
        raise ValueError("Only a moving shot has a speed")
    if seconds * speed > shot.seconds + ROUNDING:
        raise ValueError("A shot plays past the part of its source the cut chose")
    return seconds, shortest


def _need(unit: Unit) -> Need:
    """What the unit needs with the pictures it has now."""
    need = next((need for need in unit.needs if need.pictures == len(unit.pictures)), None)
    if need is None:
        raise ValueError("The group has no layout for this many pictures")
    if not (math.isfinite(need.comfortable) and 0 < need.least <= need.comfortable):
        raise ValueError("The group's length isn't one a film can have")
    return need


def _check_moments(unit: Unit, need: Need) -> None:
    moments = [*(row.enters for row in unit.pictures), unit.leaves]
    if any(at is not None and not 0 <= at <= need.comfortable for at in moments):
        raise ValueError("A moment of the group falls outside it")


def fit_units(
    cut: SettledCut,
    units: Sequence[Unit],
    beat_seconds: float,
    departed: Collection[str] = (),
    lengths: Mapping[str, float] | None = None,
) -> FittedFilm:
    """The film these units make of the cut.

    `departed` are shots and extra pictures lost since the cut was made. `lengths` are the photo lengths a plan
    kept: they stand as long as they still work with every unit of it.
    """
    fit = _Fit(cut, beat_seconds, departed)
    add = {GROUP: fit.add_group, RUN: fit.add_group, SHOT: fit.add_shot, JOIN: fit.add_join}
    left_out = 0
    # Joins last: whether one still stands depends on what moved into a group.
    for unit in sorted(units, key=lambda unit: unit.kind == JOIN):
        try:
            if unit.kind not in add:
                raise ValueError("A unit of a kind this version doesn't know")
            add[unit.kind](unit)
        except _Taken as error:
            logger.debug("A unit of the dynamic plan isn't needed: %s", error)
        except (TypeError, ValueError) as error:
            logger.debug("A unit of the dynamic plan is left out: %s", error)
            left_out += 1
    fit.grow()
    room = fit.room()
    kept = lengths if lengths is not None and not left_out and room.holds(lengths) else None
    settled = dict(kept) if kept is not None else balanced(room)
    film = FittedFilm(fit.sequence(), settled, room.over(settled), room.most_extra, left_out)
    if [key for row in film.sequence for key in row.shots] != [s.asset_id for s in cut.shots]:
        raise ValueError("The dynamic plan loses, repeats or moves a shot of the cut")
    if not room.holds(settled):
        raise ValueError("The dynamic plan makes the film too long")
    return film
