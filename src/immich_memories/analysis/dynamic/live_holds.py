"""Let a Live Photo stand for a second before it moves."""

from __future__ import annotations

import random
from collections.abc import Iterator
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import LIVE_HOLD
from immich_memories.analysis.dynamic.planned import Offer
from immich_memories.analysis.dynamic.units import SHOT, Picture, Unit

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.cut import CutShot, SettledCut

MIN_HOLD, MAX_HOLD = 1.0, 1.4
_APART = 60.0


def _choices(cut: SettledCut) -> Iterator[tuple[float, CutShot]]:
    busy = cut.taken | cut.planned.near()
    at = 0.0
    screens = cut.screens()
    for n, screen in enumerate(screens):
        shot = screen[0]
        alone = not shot.slot and not shot.overlap_after and shot.asset_id not in busy
        live = shot.moving and shot.can_stand and shot.facts.get("live_material")
        if 0 < n < len(screens) - 1 and alone and live:
            yield at, shot
        at += max(row.seconds for row in screen) - screen[-1].overlap_after


class LiveHolds:
    """Give starred Live Photos first pick, leaving a minute between holds."""

    def offers(self, cut: SettledCut) -> Iterator[Offer]:
        """Only spend time the film can add without shortening another shot."""
        room = cut.may_grow
        shown: list[float] = []
        for at, shot in sorted(_choices(cut), key=lambda pair: pair[1].favourite, reverse=True):
            if room < MIN_HOLD:
                break
            if any(abs(at - when) < _APART for when in shown):
                continue
            seed = random.Random(f"{cut.seed}|{shot.asset_id}").getrandbits(32)
            hold = random.Random(seed).uniform(MIN_HOLD, min(MAX_HOLD, room))
            unit = Unit(
                SHOT,
                (Picture(shot.asset_id, starred=shot.favourite),),
                effect=LIVE_HOLD,
                seconds=shot.seconds + hold,
                options={"seed": seed, "hold": hold},
            )
            room -= hold
            shown.append(at)
            yield Offer(unit, 1.0)
