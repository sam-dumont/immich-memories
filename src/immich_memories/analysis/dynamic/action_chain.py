"""One day's short actions, two beats each, with their own sound."""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterator
from datetime import date

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import CHAIN, CHAIN_BEATS
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.units import PASSAGE, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import ExtraVideo


class ActionChain:
    """Choose one day and offer shorter versions of the same chain if time is tight."""

    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Only offer sounds with enough speech-free footage after the peak."""
        days = defaultdict[date, list[ExtraVideo]](list)
        for piece in cut.material.videos:
            if (
                piece.sound
                and piece.begins <= piece.peak <= piece.ends - CHAIN_BEATS * cut.beat_seconds
            ):
                days[piece.taken.date()].append(piece)
        choices = [day for day, pieces in days.items() if len(pieces) >= 3]
        rng = random.Random(cut.seed)
        rng.shuffle(choices)
        for day in choices:
            beside = _beside(cut, day, days[day])
            if beside is None:
                continue
            pieces = rng.sample(days[day], min(5, len(days[day])))
            for count in range(len(pieces), 2, -1):
                ordered = sorted(pieces[:count], key=lambda p: p.taken)
                yield Unit(
                    PASSAGE,
                    tuple(_picture(piece) for piece in ordered),
                    CHAIN,
                    needs=tuple(
                        Need(n, n * CHAIN_BEATS, n * CHAIN_BEATS) for n in range(3, count + 1)
                    ),
                    beside=beside,
                    options={"seed": cut.seed},
                )
            return


def _beside(
    cut: SettledCut, day: date, pieces: list[ExtraVideo]
) -> tuple[str | None, str | None] | None:
    positions = {
        shot.asset_id: n
        for n, shot in enumerate(cut.shots)
        if shot.taken_at and shot.taken_at.date() == day
    }
    for piece in sorted(pieces, key=lambda p: p.taken):
        if piece.beside not in positions:
            continue
        n = positions[piece.beside]
        at = n + (piece.after > n)
        before = cut.shots[at - 1] if at else None
        after = cut.shots[at] if at < len(cut.shots) else None
        if after and after.card:
            continue
        return before.asset_id if before else None, after.asset_id if after else None
    return None


def _picture(piece: ExtraVideo) -> Picture:
    return Picture(
        piece.asset_id,
        "extra",
        taken_at=piece.taken.isoformat(),
        options={"peak": piece.peak, "ends": piece.ends},
    )


def action_chain(_film: FilmContext) -> ActionChain:
    """The maker for any film with effects on."""
    return ActionChain()
