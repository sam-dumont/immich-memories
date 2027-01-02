"""Show the frames of a burst just before its photo in the cut."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import replace

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_places import without_a_place
from immich_memories.analysis.dynamic.group_times import CLOSES, SHOWN
from immich_memories.analysis.dynamic.many_pictures import group_unit
from immich_memories.analysis.dynamic.units import Picture, Unit
from immich_memories.processing.group_grids import BURST, least_shown

__all__ = ["BurstPassage", "burst_passage"]

_APART = 40.0


class BurstPassage:
    """Give the starred photos first pick, then the longest bursts."""

    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """One burst at most in any forty seconds of the cut."""
        bursts = cut.material.bursts
        looks = Looks(cut.seed)
        rng = random.Random(cut.seed)
        choices = []
        at = 0.0
        for n, screen in enumerate(cut.screens()):
            shot = screen[0]
            if shot.asset_id in bursts and not (shot.moving or shot.card or shot.slot):
                rank = (shot.favourite, len(bursts[shot.asset_id]), rng.random())
                choices.append((rank, n, at, shot))
            at += max(row.seconds for row in screen) - screen[-1].overlap_after

        used = set(cut.taken)
        shown: list[float] = []
        for _, n, at, shot in sorted(choices, reverse=True):
            if shot.asset_id in used or any(abs(at - when) < _APART for when in shown):
                continue
            frames = [row for row in bursts[shot.asset_id] if row.asset_id not in used]
            if len(frames) + 1 < least_shown(BURST):
                continue
            photo = Picture(shot.asset_id, starred=shot.favourite)
            unit = group_unit(BURST, photo, frames, looks.look(BURST, n))
            first, *others = unit.pictures
            unit = replace(unit, pictures=(*others, replace(first, options={SHOWN: CLOSES})))
            if without_a_place(unit, cut):
                continue
            shown.append(at)
            used.update(unit.extra)
            yield unit


def burst_passage(film: FilmContext) -> BurstPassage | None:
    """The maker for films that can show bursts."""
    return BurstPassage() if film.may_have(BURST) else None
