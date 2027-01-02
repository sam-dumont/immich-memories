"""Quick stills of small things from different days, ending on a later photo of the film."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.day_run import day_run, quick_stills
from immich_memories.analysis.dynamic.group_choice import Layout
from immich_memories.analysis.dynamic.rules import opens_on
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.stories.shortlist import spread_evenly


@dataclass(frozen=True, slots=True)
class CloseShots:
    """Offer one group of things from at least two days."""

    layout: Layout
    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Take up to five across the period, including the first and last."""
        if not cut.material.things or len({s.own_date.date() for s in cut.shots if s.own_date}) < 2:
            return
        photos = [p for p in cut.material.photos if self.layout.shows(p.shape)]
        if not photos:
            return
        photo = max(photos, key=lambda p: p.taken)
        first, last = opens_on(cut.shots[0]), photo.taken.replace(tzinfo=None)
        things = [
            row
            for row in cut.material.things
            if row.after <= photo.position
            and first <= row.taken.replace(tzinfo=None) < last
            and self.layout.shows(row.shape)
        ]
        if len({row.taken.date() for row in things}) < 2:
            return
        # All sizes need the same photo. Only the largest that fits can claim it.
        for count in range(min(5, len(things)), 2, -1):
            yield quick_stills(cut.seed, photo, spread_evenly(things, count))


def close_shots(film: FilmContext) -> CloseShots | None:
    """Use the same screens and effect level as a run of days."""
    run = day_run(film)
    return CloseShots(run.layout) if run else None
