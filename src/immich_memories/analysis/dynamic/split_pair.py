"""Animate one of the cut's existing pairs with the time left after its other effects."""

from __future__ import annotations

import random
from collections.abc import Iterator

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import PARALLAX
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_places import without_a_place
from immich_memories.analysis.dynamic.group_times import BOTH, COMES, SHOWN, group_times
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.processing.group_grids import SPLIT
from immich_memories.processing.memory_budget import holds_a_group, memory_budget


def pair_unit(first: CutShot, second: CutShot, look: dict) -> Unit:
    """Keep capture order, even when the partner was taken before the lead photo."""
    times = group_times(SPLIT, 2)
    lead = first.facts.get("partner_of") or first.asset_id
    pictures = tuple(
        Picture(
            shot.asset_id,
            enters=times.photo if shot.asset_id == lead else times.comes[0],
            starred=shot.favourite,
            options={SHOWN: BOTH} if shot.asset_id == lead else {},
        )
        for shot in (first, second)
    )
    return Unit(
        GROUP,
        pictures,
        effect=SPLIT,
        needs=(Need(2, times.least, times.comfortable),),
        leaves=times.leaves,
        options=look | {COMES: times.comes},
    )


class SplitPair:
    """A pair uses no picture outside the cut, including when selection gave a still a partner."""

    extra_pictures = None

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Draw at most one pair per film, among the pairs whose crops are safe."""
        if cut.material.screen is None:
            return
        pairs = [(n, pair) for n, pair in enumerate(cut.screens()) if len(pair) == 2]
        random.Random(cut.seed).shuffle(pairs)
        looks = Looks(cut.seed)
        # A depth move needs a plain shot on each side, even when the pair is planned last.
        busy = cut.taken | cut.planned.near(PARALLAX)
        for n, (first, second) in pairs:
            if any(
                shot.moving or shot.asset_id in busy or shot.facts.get("kind", "still") != "still"
                for shot in (first, second)
            ):
                continue
            unit = pair_unit(first, second, looks.look(SPLIT, n))
            if not without_a_place(unit, cut):
                yield unit
                return


def split_pair(film: FilmContext) -> SplitPair | None:
    """The pair uses the same painter and memory allowance as the other groups."""
    if not film.canvas or film.canvas[0] == film.canvas[1] or not film.may_have(SPLIT):
        return None
    budget = None if film.worker else memory_budget()
    if budget and not holds_a_group(film.canvas, budget.size):
        return None
    return SplitPair()
