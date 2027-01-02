"""How long each kind of group lasts, and on which of its beats everything happens.

Music comes later, so all of it is counted in beats from the group's start. A group is as long
as its pictures need, and never made shorter by showing them faster: only the mosaic, which
stands still longest, can lose a little of that.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.processing.group_grids import (
    BURST,
    CAROUSEL,
    CLOUD,
    INSET,
    INSET_BURST,
    LARGE,
    MOSAIC,
    ONE_PERSON,
    SPLIT,
    STACK,
    STILLS,
    WALL,
)

__all__ = [
    "BOTH",
    "CLOSES",
    "COMES",
    "OPENS",
    "SHOWN",
    "GroupTimes",
    "group_times",
]

# How the photo of the film is shown in its group (`Picture.options`): full screen before the
# others come, full screen after them, or both.
SHOWN = "shown"
OPENS = "opens"
CLOSES = "closes"
BOTH = "opens and closes"
# On the unit: the beat each of the other pictures comes in on, by its place in the group.
COMES = "comes"


@dataclass(frozen=True, slots=True)
class GroupTimes:
    """`comes` is when each of the other pictures comes in, None for one with no beat of its own,
    `photo` when the group's photo takes its place among them, and `leaves` when it goes back to
    the full screen, or the last of the others goes."""

    least: float
    comfortable: float
    comes: tuple[float | None, ...]
    photo: float = 0.0
    leaves: float | None = None


def _shared(beats: Sequence[float], others: int) -> tuple[float, ...]:
    return tuple(beats[n * len(beats) // others] for n in range(others))


def _print_times(count: int, beats_per_print: float) -> GroupTimes:
    """The first print starts on screen. The last gets three more beats alone."""
    comes = tuple(float(n) * beats_per_print for n in range(count - 1))
    photo = (count - 1) * beats_per_print
    leaves = count * beats_per_print
    return GroupTimes(leaves + 3, leaves + 3, comes, photo, leaves)


def group_times(kind: str, count: int) -> GroupTimes:
    """The times of a group of this kind with so many pictures, its photo included."""
    others = count - 1
    if kind == WALL:
        # It draws back between these beats, while its pictures settle, and then stands.
        return GroupTimes(11.0, 11.0, _shared((2.0, 3.0, 4.0, 5.0), others))
    if kind == MOSAIC:
        # A column lands on each beat. Its photo has come forward by `leaves`, and stays.
        return GroupTimes(10.0, 13.0, _shared((1.0, 2.0, 3.0), others), 1.0, 10.0)
    if kind == CLOUD:
        # Its last pictures lie still up to a beat after they come, and then for three seconds.
        return GroupTimes(15.0, 15.0, _shared((3.0, 4.0, 5.0), others), 2.0, 12.0)
    if kind == CAROUSEL:
        return _print_times(count, 2.0)
    if kind == STACK:
        return _print_times(count, 1)
    if kind == LARGE:
        comes = tuple(3.0 + 2 * n for n in range(others))
        return GroupTimes(2.0 * others + 5, 2.0 * others + 5, comes, 2.0)
    if kind == SPLIT:
        # Two beats alone at either end, one per slide and four together.
        return GroupTimes(10.0, 10.0, (2.0,), leaves=8.0)
    if kind == ONE_PERSON:
        # Two beats to see who it is, one for each of the others, and two for the last.
        return GroupTimes(count + 2.0, count + 2.0, tuple(2.0 + n for n in range(others)))
    if kind == STILLS:
        # The cut after them eats into the last one, which gets a beat more.
        comes = tuple(2.0 * (n + 1) for n in range(others))
        return GroupTimes(2.0 * count + 1, 2.0 * count + 1, comes)
    if kind == BURST:
        photo = others / 6
        return GroupTimes(photo + 2, photo + 2, tuple(n / 6 for n in range(others)), photo)
    if kind == INSET:
        comes = tuple(2.0 + 3 * n for n in range(others))
        ends = 3.0 * others + 2
        return GroupTimes(ends, ends, comes, 0.0, ends)
    if kind == INSET_BURST:
        # Two beats on the main photo, a beat per picture, then room for the window to leave.
        comes = tuple(2.0 + n for n in range(others))
        ends = others + 4.0
        return GroupTimes(ends, ends, comes, 0.0, ends - 1)
    raise ValueError("Nobody knows how long such a group lasts")
