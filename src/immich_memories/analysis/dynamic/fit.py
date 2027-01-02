"""Whether a plan's units fit the cut they lie over: the one check, at planning and at render.

A unit that doesn't fit is left out alone and its shots play as the cut has them. What comes
out is the whole film: every shot of the cut once, as a shot or inside a unit, in the cut's
order, on its own side of every card, and about as long as the cut (`timing`).

A group lasts as long as its pictures need. Every group is first let in at the least it can be
looked at with, then all of them grow a beat at a time towards their comfortable length. The
time comes from the shots that moved in, then from what the film may grow (`balance`), then from the
photos around.

The units of a plan that stands are let in together, so the order they are stored in doesn't
matter. New ones come after them, the best first.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from immich_memories.analysis.dynamic.balance import Ask, Room, balanced
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.rules import (
    check_dates,
    check_moments,
    check_one_side_of_cards,
    need_of,
    shot_seconds,
)
from immich_memories.analysis.dynamic.timing import planned_seconds
from immich_memories.analysis.dynamic.units import (
    ABOUT_OUTING,
    AFTER,
    BEFORE,
    ENDING,
    GROUP,
    JOIN,
    OPENING,
    PASSAGE,
    RUN,
    SHOT,
    Need,
    Picture,
    Unit,
)
from immich_memories.processing.group_grids import SPLIT, WALL, least_shown

__all__ = ["FittedFilm", "OnScreen", "Refused", "fit_units"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OnScreen:
    """A unit in the film: the shots of the cut it stands for, and its planned seconds.

    A join stands for none and takes none; a passage and a unit of extra pictures stand for none.
    `near` is the shot whose date and place it has. `least` is the shortest it may be made.
    """

    unit: Unit
    shots: tuple[str, ...]
    seconds: float
    near: str
    least: float = 0.0


# A unit that isn't in the film, and why, said without a name.
Refused = tuple[Unit, str]


@dataclass(frozen=True, slots=True)
class FittedFilm:
    """The whole film in order, plain shots included.

    `lengths` are the photos on their own that change length, `extra` the seconds the film runs
    past the cut (negative when it is shorter), `most_extra` the most it may, and `refused` the
    units that didn't fit, each with why.
    """

    sequence: tuple[OnScreen, ...]
    lengths: Mapping[str, float] = field(default_factory=dict)
    extra: float = 0.0
    most_extra: float = 0.0
    refused: tuple[Refused, ...] = ()

    @property
    def left_out(self) -> int:
        return len(self.refused)

    @property
    def effects(self) -> tuple[OnScreen, ...]:
        """The units that are more than a plain shot, in the film's order."""
        return tuple(row for row in self.sequence if not _plain(row.unit))


class _Taken(ValueError):
    """The shots are already in another unit: the maker's second choice for them, not a fault."""


class _NoTime(ValueError):
    """The film can't pay for the unit, or would get too short with it; another may change that."""


def _plain(unit: Unit) -> bool:
    return unit.kind == SHOT and unit == _plain_shot(unit.pictures[0].asset_id)


def _plain_shot(asset_id: str) -> Unit:
    return Unit(SHOT, (Picture(asset_id),))


@dataclass(slots=True)
class _Group:
    """A unit counted in beats, on the shots from `start` up to `end`, or between two of them."""

    unit: Unit
    need: Need
    freed: float
    beats: float
    most: float
    start: int
    end: int
    near: str


class _Fit:
    """The units accepted so far."""

    def __init__(self, cut: SettledCut, beat_seconds: float, departed: Collection[str]) -> None:
        self.cut, self.beat, self.departed = cut, beat_seconds, frozenset(departed)
        self.position = {shot.asset_id: n for n, shot in enumerate(cut.shots)}
        self.groups: dict[str, _Group] = {}
        # Where a passage or a unit of extra pictures stands: before the shot at that position.
        self.between: dict[int, str] = {}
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
            key: Ask(
                planned_seconds(group.beats, self.beat) - group.freed,
                planned_seconds(group.most, self.beat) - group.freed,
                group.start,
                group.end,
                passage=group.unit.kind == PASSAGE,
                least=planned_seconds(group.need.least, self.beat) - group.freed,
                whole_map=planned_seconds(group.need.least, self.beat)
                if group.unit.options.get("whole")
                else 0.0,
                about=float(group.unit.options.get(ABOUT_OUTING, 0.0)),
                photo_run=frozenset(group.unit.options.get("photo_run", ())),
            )
            for key, group in self.groups.items()
        }
        for key, row in self.shots.items():
            place, left = self.position[key], row.seconds - self.shot(key).seconds
            asked[key] = Ask(left, left, place, place + 1, least=left)
        return Room(self.cut, asked, self.inside.keys() | self.shots.keys())

    @property
    def has_time(self) -> bool:
        room = self.room()
        return room.pays and room.stays_full

    def admit(self, units: Sequence[Unit], *, together: bool = False) -> list[Refused]:
        """Let these units in and return the ones that don't fit; joins wait for `add_join`.

        One without time is tried again after the others: they may leave some. `together`
        leaves the time to the caller, who checks it for all of them at once.
        """
        waiting = [unit for unit in units if unit.kind != JOIN]
        refused: list[Refused] = []
        while waiting:
            late = []
            for unit in waiting:
                try:
                    self._add(unit, together)
                except _NoTime as error:
                    late.append((unit, str(error)))
                except (TypeError, ValueError) as error:
                    refused += _refused(unit, error)
            if len(late) == len(waiting):
                return refused + late
            waiting = [unit for unit, _ in late]
        return refused

    def _add(self, unit: Unit, together: bool) -> None:
        add = {
            GROUP: self.add_group,
            RUN: self.add_group,
            SHOT: self.add_shot,
            PASSAGE: self.add_passage,
        }
        if unit.kind not in add:
            raise ValueError("A unit of a kind this version doesn't know")
        undo = add[unit.kind](unit)
        if not together and not self.has_time:
            undo()
            raise _NoTime("The film has no time for this unit, or too much left")

    def _place_group(self, unit: Unit, whole: Need | None) -> _Group:
        """Where the group plays and how much time its shots leave for it."""
        need = need_of(unit, self.beat)
        # A stored length was settled for all the pictures; with fewer the need decides again.
        most = _most(unit, need) if need is whole else need.comfortable
        start, end, near = self._stands(unit)
        if unit.repeated and self.cut.shots[-1].moving:
            # A moving finale plays exactly the window selected, with the pullback
            # scaled to it. It can neither lend nor borrow time.
            freed = self.cut.shots[-1].seconds
            most = freed / self.beat
            need = replace(need, least=most, comfortable=most)
        else:
            # Adding a shot where every join fades adds one more overlap.
            freed = (
                self.cut.freed_seconds(unit.chosen) if unit.chosen else self.cut.overlap_of_one_more
            )
        return _Group(unit, need, freed, need.least, most, start, end, near)

    def add_group(self, unit: Unit):
        if unit.seconds is not None or unit.speed is not None:
            raise ValueError("A group's length is counted in beats")
        whole = next((need for need in unit.needs if need.pictures == len(unit.pictures)), None)
        check_moments(unit, self.beat)
        unit = self._with_what_is_left(unit)
        self._check_pictures(unit)
        if unit.effect == SPLIT and (
            len(unit.chosen) != 2 or any(self.shot(key).slot != unit.chosen for key in unit.chosen)
        ):
            raise ValueError("The photos no longer share a screen")
        group = self._place_group(unit, whole)
        self.groups[unit.key] = group
        self.inside.update(dict.fromkeys(unit.chosen, unit.key))
        self.extra.update(unit.added)
        if group.start == group.end:
            self.between[group.start] = unit.key

        def undo() -> None:
            del self.groups[unit.key]
            for asset_id in unit.chosen:
                del self.inside[asset_id]
            self.extra.difference_update(unit.added)
            if group.start == group.end:
                del self.between[group.start]

        return undo

    def add_passage(self, unit: Unit):
        """Let in something of its own length between two shots that follow each other."""
        fixed = (unit.seconds, unit.speed, unit.leaves, unit.at, unit.anchor)
        if unit.chosen or len(unit.beside) != 2 or any(value is not None for value in fixed):
            raise ValueError("A passage has two neighbours, a length in beats and extra pictures")
        planned = unit
        unit = self._with_what_is_left(unit)
        if unit.pictures:
            self._check_pictures(unit)
        need = need_of(unit, self.beat)
        place = self._place_between(*unit.beside)
        self._check_free(place)
        shots = self.cut.shots
        # A recorded day without shots stands on the earlier side of the next day's card.
        if place < len(shots) and shots[place].card and not unit.options.get("between_days"):
            raise ValueError("A card already stands between these shots")
        # It cuts from the one and into the other, so a fade between them plays no more.
        freed = -shots[place - 1].overlap_after if 0 < place < len(shots) else 0.0
        near = shots[max(0, place - 1)].asset_id
        # A stored length was settled for all the pictures; with fewer the need decides again.
        most = _most(unit, need) if unit is planned else need.comfortable
        self.groups[unit.key] = _Group(unit, need, freed, need.least, most, place, place, near)
        self.between[place] = unit.key
        self.extra.update(unit.extra)

        def undo() -> None:
            del self.groups[unit.key]
            del self.between[place]
            self.extra.difference_update(unit.extra)

        return undo

    def _place_between(self, before: str | None, after: str | None) -> int:
        """The position between two neighbours, None being the film's title or its ending."""
        if before is after is None:
            raise ValueError("A passage names none of the film's shots")
        end = len(self.cut.shots)
        comes_after = 0 if before is None else self.position[self.shot(before).asset_id] + 1
        goes_before = end if after is None else self.position[self.shot(after).asset_id]
        if comes_after != goes_before:
            raise ValueError("A passage's shots don't follow each other")
        return comes_after

    def _stands(self, unit: Unit) -> tuple[int, int, str]:
        """The shots a unit takes the place of, and the one it is dated like."""
        if not unit.chosen:
            return self._stands_beside(unit)
        if unit.at is not None or unit.anchor is not None:
            raise ValueError("A group stands where its shots are")
        start = self.position[unit.chosen[0]]
        end = self.position[unit.chosen[-1]] + 1
        check_one_side_of_cards(self.cut, start, end)
        if any(start < place < end for place in self.between):
            raise _Taken("Another unit stands between these shots")
        if unit.added:
            check_dates(unit, self.cut, start, end)
        return start, end, unit.chosen[0]

    def _stands_beside(self, unit: Unit) -> tuple[int, int, str]:
        """Where a unit of extra pictures goes, which takes the place of no shot."""
        place, near = self._place(unit)
        self._check_free(place)
        # An opening or an ending looks at the whole film; anywhere else the dates go in order.
        if unit.at in {BEFORE, AFTER}:
            check_dates(unit, self.cut, place, place, after=unit.at == AFTER)
        return place, place, near

    def _check_free(self, place: int) -> None:
        """Whether something can stand before the shot at this position."""
        if 0 < place < len(self.cut.shots):
            before, after = self.cut.shots[place - 1 : place + 1]
            if before.slot and before.slot == after.slot:
                raise ValueError("A unit stands inside a shared screen")
            if self.inside.get(before.asset_id, "") == self.inside.get(after.asset_id):
                raise _Taken("Another unit has the shots on both sides")
        if place in self.between:
            raise _Taken("Another unit already stands there")

    def _place(self, unit: Unit) -> tuple[int, str]:
        shots = self.cut.shots
        if unit.at in {OPENING, ENDING} and unit.anchor is None and shots:
            opens = unit.at == OPENING
            return (0, shots[0].asset_id) if opens else (len(shots), shots[-1].asset_id)
        if unit.at in {BEFORE, AFTER} and unit.anchor is not None:
            self.shot(unit.anchor)
            return self.position[unit.anchor] + (unit.at == AFTER), unit.anchor
        raise ValueError("A unit without a shot of the cut doesn't say where it stands")

    def _check_pictures(self, unit: Unit) -> None:
        names = [*unit.chosen, *unit.extra]
        if not names or len(set(names)) != len(names):
            raise ValueError("A group shows a picture twice, or none at all")
        for row in unit.pictures:
            if row.role == "chosen" and self.shot(row.asset_id).favourite and not row.starred:
                raise ValueError("A group takes a starred photo without saying so")
        if (self.inside.keys() | self.shots.keys()) & set(unit.chosen):
            raise _Taken("Another unit already has one of these shots")
        if list(unit.chosen) != sorted(unit.chosen, key=self.position.__getitem__):
            raise ValueError("A group shows its shots out of the film's order")
        if self.extra & set(unit.extra):
            raise _Taken("Another unit already has one of these pictures")
        if self.position.keys() & set(unit.added):
            raise ValueError("An extra picture is already in the film")
        if unit.repeated:
            self._check_closing_wall(unit)

    def _check_closing_wall(self, unit: Unit) -> None:
        repeated = unit.repeated
        if len(repeated) < least_shown(WALL) - 1 or not repeated <= self.position.keys():
            raise ValueError("A closing wall needs eight earlier shots of this cut")
        last = self.cut.shots[-1]
        if unit.chosen != (last.asset_id,) or last.slot:
            raise ValueError("Only a wall around the last shot can repeat film pictures")

    def _with_what_is_left(self, unit: Unit) -> Unit:
        """The unit without the pictures whose sources are lost, extra ones included."""
        missing = {key for key in unit.chosen if key not in self.position}
        if not missing <= self.departed:
            raise ValueError("A group misses one of its shots")
        missing |= self.departed & set(unit.extra)
        left = tuple(row for row in unit.pictures if row.asset_id not in missing)
        return replace(unit, pictures=left) if missing else unit

    def add_shot(self, unit: Unit):
        if len(unit.pictures) != 1 or len(unit.chosen) != 1:
            raise ValueError("A shot is one picture of the cut")
        counted = (unit.beats, unit.leaves, unit.at, unit.anchor)
        if unit.needs or any(value is not None for value in counted):
            raise ValueError("A shot's length is in seconds, and its place its own")
        shot = self.shot(unit.chosen[0])
        if shot.asset_id in self.inside or shot.asset_id in self.shots:
            raise _Taken("Another unit already has this shot")
        if shot.slot:
            raise ValueError("The shot shares its screen with another one")
        seconds, shortest = shot_seconds(unit, shot, self.cut.shortest_photo)
        key = shot.asset_id
        self.shots[key] = OnScreen(unit, (key,), seconds, key, shortest)
        # A photo with an effect of its own can't lend its time to a group any more.
        return lambda: self.shots.pop(key)

    def add_join(self, unit: Unit) -> None:
        timed = (unit.beats, unit.seconds, unit.speed, unit.leaves, unit.at, unit.anchor)
        if any(value is not None for value in timed) or unit.needs:
            raise ValueError("A join takes no time")
        if len(unit.pictures) != 2 or len(unit.chosen) != 2:
            raise ValueError("A join has the shot before it and the shot after it")
        before, after = (self.shot(asset_id) for asset_id in unit.chosen)
        place = self.position[after.asset_id]
        if place != self.position[before.asset_id] + 1 or place in self.between:
            raise ValueError("A join's shots don't follow each other")
        same_group = self.inside.get(before.asset_id, "") == self.inside.get(after.asset_id)
        if same_group or (before.slot and before.slot == after.slot):
            raise ValueError("A join falls inside a group or a shared screen")
        if before.asset_id in self.joins:
            raise _Taken("Another unit already joins these shots")
        self.joins[before.asset_id] = OnScreen(unit, (), 0.0, before.asset_id)

    def grow(self) -> None:
        """Give every group a beat more in turn, up to its comfortable length."""
        growing = list(self.groups.values())
        while growing:
            still = []
            for group in growing:
                was = group.beats
                group.beats = min(group.most, was + 1)
                if group.beats > was and self.room().pays:
                    still.append(group)
                else:
                    group.beats = was
            growing = still

    def sequence(self) -> tuple[OnScreen, ...]:
        film: list[OnScreen] = []
        for place, shot in enumerate(self.cut.shots):
            key = shot.asset_id
            if place in self.between:
                film.append(self._on_screen(self.groups[self.between[place]]))
            if key in self.groups:
                film.append(self._on_screen(self.groups[key]))
            elif key not in self.inside:
                plain = OnScreen(_plain_shot(key), (key,), shot.seconds, key)
                film.append(self.shots.get(key, plain))
            if key in self.joins:
                film.append(self.joins[key])
        if ending := self.between.get(len(self.cut.shots)):
            film.append(self._on_screen(self.groups[ending]))
        return tuple(film)

    def _on_screen(self, group: _Group) -> OnScreen:
        return OnScreen(
            replace(group.unit, beats=group.beats),
            group.unit.chosen,
            planned_seconds(group.beats, self.beat),
            group.near,
            planned_seconds(group.need.least, self.beat),
        )


def _most(unit: Unit, need: Need) -> float:
    """The longest a unit may get: its comfortable length, or the one the film gave it before."""
    if unit.beats is None:
        return need.comfortable
    return min(need.comfortable, max(need.least, unit.beats))


def _refused(unit: Unit, error: Exception) -> list[Refused]:
    if isinstance(error, _Taken):
        logger.debug("A unit of the dynamic plan isn't needed: %s", error)
        return []
    logger.debug("A unit of the dynamic plan is left out: %s", error)
    return [(unit, str(error))]


def _broken_routes(fit: _Fit) -> list[Unit]:
    """The pieces of a map have to run from the start to the planned end, in screen order. A lost
    stop would leave a jump in the line, even if all the remaining pieces fit."""
    routes: dict[tuple[str, int], list[_Group]] = {}
    for group in fit.groups.values():
        options = group.unit.options
        if group.unit.kind == PASSAGE and "piece" in options:
            routes.setdefault((options["day"], options["seed"]), []).append(group)
    broken = []
    for groups in routes.values():
        units = [group.unit for group in sorted(groups, key=lambda group: group.start)]
        pieces = [unit.options["piece"] for unit in units]
        starts = [piece["since"] for piece in pieces]
        ends = [piece["until"] for piece in pieces]
        end = ends[-1] if pieces[-1].get("stops_here") else None
        if [None, *ends] != [*starts, end]:
            broken.extend(units)
    return broken


def fit_units(
    cut: SettledCut,
    units: Sequence[Unit],
    beat_seconds: float,
    departed: Collection[str] = (),
    lengths: Mapping[str, float] | None = None,
    proposed: Sequence[Unit] = (),
    lasts: float | None = None,
) -> FittedFilm:
    """The film these units make of the cut.

    `units` are a plan's, which fitted together before; `proposed` ones come on top of them, the
    best first. `departed` are sources lost since the cut was made. `lengths` are the photo
    lengths a plan kept: they stand as long as they still work with every unit of it. `lasts` is
    how far past the cut the film was planned to run before it lost a unit: the photos take over
    what they can of that, so it still ends with the song made for it.
    """
    fit = _Fit(cut, beat_seconds, departed)
    refused = fit.admit(units, together=True)
    if not fit.has_time:
        fit = _Fit(cut, beat_seconds, departed)
        refused = fit.admit(units)
    refused += fit.admit(proposed)
    if broken := _broken_routes(fit):
        gaps = {unit.beside for unit in broken}

        def stays(unit: Unit) -> bool:
            return unit.beside not in gaps or "piece" not in unit.options

        remaining = list(filter(stays, units))
        offered = list(filter(stays, proposed))
        whole = fit_units(cut, remaining, beat_seconds, departed, None, offered, lasts)
        lost = [(unit, "Another piece of this map is missing") for unit in broken]
        return replace(whole, refused=(*whole.refused, *lost))
    # Joins last: whether one still stands depends on what moved into a group.
    for unit in (unit for unit in (*units, *proposed) if unit.kind == JOIN):
        try:
            fit.add_join(unit)
        except ValueError as error:
            refused += _refused(unit, error)
    fit.grow()
    room = fit.room()
    kept = lengths if lengths is not None and not refused and room.holds(lengths) else None
    settled = dict(kept) if kept is not None else balanced(room, lasts)
    film = FittedFilm(fit.sequence(), settled, room.over(settled), room.most_extra, tuple(refused))
    if [key for row in film.sequence for key in row.shots] != [s.asset_id for s in cut.shots]:
        raise ValueError("The dynamic plan loses, repeats or moves a shot of the cut")
    if not room.holds(settled):
        raise ValueError("The dynamic plan makes the film too long or too short")
    return film
