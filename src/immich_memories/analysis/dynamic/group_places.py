"""Whether every picture of a planned group has a place in it, asked before the film counts on it.

It asks what the drawing asks (`processing.group_layouts.lay_out`), of the same pictures in the same
order. Where one has none, the plan shows another picture or another kind of group.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime

from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_times import COMES, SHOWN
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.structure.group_material import ExtraPicture
from immich_memories.processing.group_grids import CELLS, KINDS, UPRIGHT, frame_of, most_shown
from immich_memories.processing.group_layouts import counted_size, decoded_box, lay_out
from immich_memories.processing.group_scene import GroupMoments, NoPlace, full_screen
from immich_memories.processing.join_policy import parse_taken_at

__all__ = ["SPARE", "shown_rows", "with_places", "without_a_place"]

# An extra picture that is only shown when the file of another one can't be read. Nobody knows
# before the group is drawn.
SPARE = "spare"


def shown_rows(unit: Unit, frame: str) -> list[int] | None:
    """Which of its pictures a group shows: its photo first, then by date as many others as there
    are places. The spare ones come after the rest, so they only take the places of lost pictures.
    None when its photo is gone, or too many of the others."""
    rows = unit.pictures
    # Spare ones never make it larger than planned.
    planned_for = len(unit.options.get(COMES) or rows[1:]) + 1
    cells = unit.options.get(CELLS, UPRIGHT)
    count = most_shown(unit.effect or "", min(planned_for, len(rows)), frame, cells)
    main = [n for n, row in enumerate(rows) if row.options.get(SHOWN)]
    if count is None or len(main) != 1:
        return None
    # The film's own photos first: whichever others are lost, they have no other place in it.
    others = sorted(
        (n for n in range(len(rows)) if n not in main),
        key=lambda n: (rows[n].options.get(SPARE) is True, rows[n].role != "chosen"),
    )
    return [
        *main,
        *sorted(
            others[: count - 1],
            key=lambda n: (parse_taken_at(rows[n].taken_at) or datetime.min).replace(tzinfo=None),
        ),
    ]


def without_a_place(unit: Unit, cut: SettledCut) -> frozenset[str]:
    """The pictures this group could not show, as the drawing would find out. None in a film
    nobody knows the screen of."""
    screen = cut.material.screen
    if screen is None or unit.effect not in KINDS:
        return frozenset()
    shown = shown_rows(unit, frame_of(screen.canvas))
    if shown is None:
        return frozenset(row.asset_id for row in unit.pictures)
    rows = [unit.pictures[n] for n in shown]
    box = decoded_box(unit.effect, screen.canvas, len(rows))
    pictures = [screen.picture(row.asset_id, box) for row in rows]
    beat = cut.beat_seconds
    comes = sorted({row.enters * beat for row in rows[1:] if row.enters is not None})
    moments = GroupMoments(
        tuple(comes),
        None if unit.leaves is None else unit.leaves * beat,
        unit.needs[0].comfortable * beat,
        (rows[0].enters or 0.0) * beat,
    )
    photo = full_screen(0, rows[0].asset_id, pictures[0], counted_size(screen.canvas)[0])
    try:
        lay_out(unit.effect, screen.canvas, pictures, moments, dict(unit.options), photo)
    except NoPlace as error:
        return frozenset(rows[n].asset_id for n in error.indices)
    return frozenset()


def with_places(
    make: Callable[[Sequence[ExtraPicture]], Unit | None],
    extras: Sequence[ExtraPicture],
    cut: SettledCut,
) -> Unit | None:
    """What this makes of these extra pictures, less those that have no place in it. None where a
    photo of the film has none, or too few are left."""
    left = list(extras)
    while (unit := make(left)) is not None and (lost := without_a_place(unit, cut)):
        stay = [extra for extra in left if extra.asset_id not in lost]
        if len(stay) + len(lost) > len(left):
            return None
        left = stay
    return unit
