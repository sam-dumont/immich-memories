"""Where a film shows its person through time: once, in one place on the screen, on other days.

It stands where its last picture was taken, so the pictures lead up to where the film is and the film goes
on from there. The run is a group like the others and takes the place of the one due nearest, so a film
never has more of them for it. A month's card is about what comes after it, so the run closes a month and
never opens one.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_places import without_a_place
from immich_memories.analysis.dynamic.group_times import COMES, OPENS, SHOWN, group_times
from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.dynamic.units import AFTER, BEFORE, GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import PersonRun
from immich_memories.processing.group_grids import ONE_PERSON, least_shown
from immich_memories.processing.group_person import BODIES

__all__ = ["PersonPassage", "person_passage", "person_unit", "times_around_a_run"]

# A film with fewer groups keeps them for pictures of its own days.
_GROUPS_AT_LEAST = 2
# It stands where it was taken, so it may be further from its time than another group.
_AROUND = 12.0
# With so many groups they are evenly spaced, and all of them can move for it.
_SPACED = 3


@dataclass(frozen=True, slots=True)
class PersonPassage:
    """The run the film shows, which of its groups it stands for, and the shot it stands before."""

    number: int
    before: int
    unit: Unit
    # Seconds from the time of the group it stands for to its place.
    late: float


def person_passage(
    cut: SettledCut,
    runs: Iterable[PersonRun],
    times: dict[int, float],
    around: float = _AROUND,
) -> PersonPassage | None:
    """The first of these runs, the best first, that has a place in the film, whole or without its
    last pictures."""
    if len(times) < _GROUPS_AT_LEAST:
        return None
    starts = _starts(cut)
    for run in _ways_to_end(runs):
        before = run.pictures[-1].after
        if not 0 < before < len(cut.shots):
            continue
        number = min(times, key=lambda n: abs(times[n] - starts[before]))
        if abs(times[number] - starts[before]) > around:
            continue
        unit = _placed(cut, person_unit(run), before)
        if without_a_place(unit, cut):
            continue
        if fit_units(cut, (), cut.beat_seconds, proposed=(unit,)).effects:
            return PersonPassage(number, before, unit, starts[before] - times[number])
    return None


def times_around_a_run(
    cut: SettledCut,
    times: dict[int, float],
    *,
    apart: float,
    within: tuple[float, float],
) -> dict[int, float]:
    """When the groups are due, all of them moved alike where no run of the person has a place near
    one otherwise: so they stay as far `apart`, `within` these seconds of the film."""
    runs = cut.material.person_runs
    if len(times) < _SPACED or person_passage(cut, runs, times):
        return times
    run = person_passage(cut, runs, times, around=apart / 2)
    if run is None:
        return times
    moved = {number: at + run.late for number, at in times.items()}
    first, last = min(moved), max(moved)
    moved = {first - 1: moved[first] - apart, **moved, last + 1: moved[last] + apart}
    return {number: at for number, at in moved.items() if within[0] <= at < within[1]}


def _ways_to_end(runs: Iterable[PersonRun]) -> list[PersonRun]:
    """The runs and all their beginnings that are long enough, those with most pictures first."""
    least = least_shown(ONE_PERSON)
    ways = [
        PersonRun(run.pictures[:count], run.boxes[:count])
        for run in runs
        for count in range(least, len(run.pictures) + 1)
    ]
    return sorted(ways, key=lambda run: -len(run.pictures))


def _starts(cut: SettledCut) -> Sequence[float]:
    starts, at = [], 0.0
    for shot in cut.shots:
        starts.append(at)
        at += shot.seconds - shot.overlap_after
    return starts


def _placed(cut: SettledCut, unit: Unit, before: int) -> Unit:
    # Before a card, not behind it: it belongs to what the film has just shown.
    if cut.shots[before].card:
        return replace(unit, at=AFTER, anchor=cut.shots[before - 1].asset_id)
    return replace(unit, at=BEFORE, anchor=cut.shots[before].asset_id)


def person_unit(run: PersonRun) -> Unit:
    """The run as a unit that has no place yet."""
    count = len(run.pictures)
    times = group_times(ONE_PERSON, count)
    pictures = tuple(
        Picture(
            row.asset_id,
            "extra",
            at,
            row.taken.isoformat(),
            options={SHOWN: OPENS} if number == 0 else {},
        )
        for number, (row, at) in enumerate(zip(run.pictures, (0.0, *times.comes), strict=True))
    )
    return Unit(
        GROUP,
        pictures,
        effect=ONE_PERSON,
        needs=tuple(
            Need(number, times.least, times.comfortable)
            for number in range(count, least_shown(ONE_PERSON) - 1, -1)
        ),
        options={
            COMES: times.comes,
            TIME_PASSES: True,
            BODIES: {row.asset_id: box for row, box in zip(run.pictures, run.boxes, strict=True)},
        },
    )
