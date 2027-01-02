"""Pull back from the final shot to a wall of the film's own pictures."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, replace
from operator import itemgetter

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_choice import Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_places import without_a_place
from immich_memories.analysis.dynamic.group_times import COMES, OPENS, SHOWN, group_times
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.processing import memory_budget
from immich_memories.processing.group_grids import WALL, grids, least_shown


@dataclass(frozen=True)
class ClosingCollage:
    """Reserve only the last shot. The other shots still play in their own places."""

    frame: str
    extra_pictures = None

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Close on the last free shot only when it has its own screen."""
        if len(cut.shots) < least_shown(WALL):
            return
        last = cut.shots[-1]
        if last.slot or last.asset_id in cut.taken:
            return
        look = Looks(cut.seed).look(WALL, len(cut.shots) - 1)
        rng = random.Random(look["seed"])
        choices = list(layouts(WALL, self.frame))
        rng.shuffle(choices)
        # Complete just the next row with vetted extras. Otherwise use the largest
        # grid these shots fill, sampling across the whole film.
        shots = len(cut.shots)
        sizes = [
            (grid.pictures, layout)
            for layout in choices
            for grid in grids(WALL, self.frame, layout.cells)
            if grid.pictures <= shots + len(cut.material.extras)
        ]
        largest = min((count for count, _ in sizes if count >= shots), default=shots)
        for count, layout in sorted(sizes, key=itemgetter(0), reverse=True):
            if count > largest:
                continue
            if wall := _placed(cut, _wall(cut, count, layout, look, rng)):
                yield wall
                return


def _placed(cut: SettledCut, unit: Unit) -> Unit | None:
    """Replace only the tiles that would crop faces or enlarge a picture too far."""
    repeated = unit.repeated
    earlier = (
        Picture(shot.asset_id, "extra", options={"again": True})
        for shot in cut.shots[:-1]
        if shot.asset_id not in repeated
    )
    fillers = (
        Picture(row.asset_id, "extra", taken_at=row.taken.isoformat())
        for row in cut.material.extras[len(unit.added) :]
    )
    rows = list(unit.pictures)
    while lost := without_a_place(unit, cut):
        if unit.key in lost:
            return None
        for n, row in enumerate(rows):
            if row.asset_id not in lost:
                continue
            other = next(earlier if row.options.get("again") else fillers, None)
            if other is None:
                return None
            rows[n] = replace(other, enters=row.enters)
        unit = replace(unit, pictures=tuple(rows))
    return unit


def _wall(cut: SettledCut, count: int, layout: Layout, look: dict, rng: random.Random) -> Unit:
    last = cut.shots[-1]
    times = group_times(WALL, count)
    chosen = Picture(
        last.asset_id, enters=times.photo, starred=last.favourite, options={SHOWN: OPENS}
    )
    others = rng.sample(cut.shots[:-1], min(count, len(cut.shots)) - 1)
    enters = iter(times.comes)
    rows = [Picture(s.asset_id, "extra", next(enters), options={"again": True}) for s in others]
    for filler in cut.material.extras[: count - len(others) - 1]:
        rows.append(Picture(filler.asset_id, "extra", next(enters), filler.taken.isoformat()))
    return Unit(
        GROUP,
        (chosen, *rows),
        effect=WALL,
        needs=(Need(count, times.least, times.comfortable),),
        options=look | layout.options | {COMES: times.comes},
    )


def closing_collage(film: FilmContext) -> ClosingCollage | None:
    """Use the same grids, levels and memory check as a wall earlier in the film."""
    frame = shape_of_film(film.orientation)
    if not frame or not film.may_have(WALL):
        return None
    budget = None if film.worker else memory_budget.memory_budget()
    if film.canvas and budget and not memory_budget.holds_a_group(film.canvas, budget.size):
        return None
    return ClosingCollage(frame)
