"""Play one favourite video between the photos taken either side of it."""

from __future__ import annotations

import random
from collections.abc import Iterator
from itertools import groupby

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import CHAIN
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.rules import wall_clock
from immich_memories.analysis.dynamic.units import PASSAGE, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import ExtraVideo

_MIN_PHOTOS = 5
_APART = 60.0
_LONGEST = 2.5


class BrokenRun:
    """Offer one piece per run, at least a minute apart."""

    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Pick among the favourites left after the chain of sounds."""
        pieces = [p for p in cut.material.videos if p.starred]
        if not pieces:
            return
        rng = random.Random(cut.seed)
        times = _gaps(cut)
        earliest = 0.0
        for moving, group in groupby(range(len(cut.shots)), key=lambda n: cut.shots[n].moving):
            run = list(group)
            if moving or len(run) < _MIN_PHOTOS:
                continue
            choices = [
                (n, piece)
                for n in run[1:]
                if n in times and times[n] >= earliest
                for piece in _between(cut, n, pieces)
            ]
            if choices:
                n, piece = rng.choice(choices)
                yield _passage(cut, run, n, piece)
                earliest = times[n] + _APART


def _gaps(cut: SettledCut) -> dict[int, float]:
    """Time before each screen. Two pictures sharing one have no gap between them."""
    times = {}
    n, at = 0, 0.0
    for screen in cut.screens():
        times[n] = at
        n += len(screen)
        at += max(row.seconds for row in screen) - screen[-1].overlap_after
    return times


def _between(cut: SettledCut, n: int, pieces: list[ExtraVideo]) -> Iterator[ExtraVideo]:
    before, after = cut.shots[n - 1 : n + 1]
    if after.card or before.asset_id in cut.taken or after.asset_id in cut.taken:
        return
    left, right = wall_clock(before.own_date), wall_clock(after.own_date)
    if left is None or right is None:
        return
    for piece in pieces:
        if left < piece.taken.replace(tzinfo=None) < right:
            yield piece


def _passage(cut: SettledCut, run: list[int], n: int, piece: ExtraVideo) -> Unit:
    ends = min(piece.ends, piece.begins + _LONGEST)
    beats = (ends - piece.begins) / cut.beat_seconds
    picture = Picture(
        piece.asset_id,
        "extra",
        taken_at=piece.taken.isoformat(),
        options={"begins": piece.begins, "ends": ends},
    )
    return Unit(
        PASSAGE,
        (picture,),
        CHAIN,
        needs=(Need(1, beats, beats),),
        beside=(cut.shots[n - 1].asset_id, cut.shots[n].asset_id),
        options={"seed": cut.seed, "photo_run": [cut.shots[i].asset_id for i in run]},
    )


def broken_run(_film: FilmContext) -> BrokenRun:
    """The maker for any film with effects on."""
    return BrokenRun()
