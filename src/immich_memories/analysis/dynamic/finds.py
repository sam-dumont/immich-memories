"""What a finder says about two shots of the film that go into each other (`found_joins`).

Which two they are, and what on them makes it possible, all in shares of the pictures themselves.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, SupportsFloat

from immich_memories.analysis.corpus.moment_grouping import MOMENT_RADIUS_METRES, metres_between
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.processing.drawn_joins import CARRY_ON, CROSSING, OPENING

__all__ = [
    "Finder",
    "FinderBuilder",
    "FoundJoin",
    "behind_what_crosses",
    "carried_on",
    "goes_forward",
    "time_passed",
    "through_an_opening",
    "two_scenes",
]

# x and y as shares of the picture, from its top left corner.
Point = tuple[float, float]
# How high a horizon is at the picture's left edge and at its right one.
Horizon = tuple[float, float]
# Left, top, right, bottom.
Box = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class FoundJoin:
    """`before` goes into `after`. `marks` is what the drawing needs to know about the two
    pictures, and `worth` says which of several is the better one. A join that shows how much time
    has `passed` (`time_passed`) is chosen by that first."""

    kind: str
    before: str
    after: str
    marks: Mapping[str, Any] = field(default_factory=dict)
    worth: float = 0.0
    passed: tuple[float, int] = (0.0, 0)


def through_an_opening(
    before: str,
    after: str,
    outline: Sequence[Point],
    horizons: tuple[Horizon, Horizon] | None = None,
    worth: float = 0.0,
    *,
    floor: bool = False,
    people: tuple[Iterable[Box], Iterable[Box]] = ((), ()),
) -> FoundJoin:
    """Through an arch, a doorway, a ring: `outline` is what the next shot is seen in. With a
    horizon seen in it and one in the next picture, the two are kept at one height. `floor`: the
    ground goes on through it. `people`: where they are on each picture;
    with one in the opening, the two shots cut plainly."""
    marks: dict[str, Any] = {
        "outline": _points(outline),
        "floor": floor,
        "people": [[_numbers(box) for box in boxes] for boxes in people],
    }
    if horizons is not None:
        marks["horizon"], marks["next_horizon"] = (_numbers(horizon) for horizon in horizons)
    return FoundJoin(OPENING, before, after, marks, worth)


def behind_what_crosses(
    before: str,
    after: str,
    track: Iterable[tuple[SupportsFloat, Sequence[float], Sequence[float]]],
    worth: float = 0.0,
) -> FoundJoin:
    """Behind something that passes right before the lens of a video. `track` is as in
    `processing.join_crossing`: when, the edge it leads with, the edge it trails with."""
    rows = [[float(at), _numbers(leads), _numbers(trails)] for at, leads, trails in track]
    return FoundJoin(CROSSING, before, after, {"track": rows}, worth)


def carried_on(
    before: str,
    after: str,
    marks: Mapping[str, Any],
    worth: float = 0.0,
) -> FoundJoin:
    """Somebody walks on from one video into the next. `marks` is as in
    `processing.join_carry_on`: them on both, and where the two pictures meet."""
    return FoundJoin(CARRY_ON, before, after, marks, worth)


def _numbers(values: Iterable[SupportsFloat]) -> list[float]:
    return [round(float(value), 5) for value in values]


def _points(outline: Iterable[Point]) -> list[list[float]]:
    return [_numbers(point) for point in outline]


def two_scenes(before: CutShot, after: CutShot) -> bool:
    """These joins carry the film to another day, or to another place on the same one."""
    if before.own_date is None or after.own_date is None:
        return False
    if before.own_date.date() != after.own_date.date():
        return True
    if before.place is None or after.place is None:
        return False
    return metres_between(before.place, after.place) > MOMENT_RADIUS_METRES


def goes_forward(before: CutShot, after: CutShot) -> bool:
    """Whether the second one is of the same day or a later one, on the pictures' own clocks. One
    movement that goes on through two videos shows time passing, so it never goes back."""
    if before.own_date is None or after.own_date is None:
        return False
    return after.own_date.date() >= before.own_date.date()


def time_passed(first: datetime, second: datetime, births: Iterable[date]) -> tuple[float, int]:
    """How much time a join over these two shows: the days between them as a share of the age of the
    people on them at the first one, and the days themselves. Half a year is a lot at one and little
    at forty; of several people the youngest counts. Without a birth date only the days do."""
    days = abs((second.date() - first.date()).days)
    ages = [(first.date() - born).days for born in births]
    return (days / max(1, min(ages)) if ages else 0.0), days


Finder = Callable[[SettledCut], Iterable[FoundJoin]]
# Makes the finder for one film, or none when the film has no use for it.
FinderBuilder = Callable[[FilmContext], Finder | None]
