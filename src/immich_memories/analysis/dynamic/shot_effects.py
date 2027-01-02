"""Which single shots of a film get an effect, and which one.

Each kind of effect says on which shots it would work and how well (`Offer`). The film's seed then
chooses among all of them together, starred offers first. Within a draw every kind has the same
chance as a whole: one that fits a single shot isn't drowned by one that fits forty. The film never
shows the same effect twice in a row, whoever planned the one beside it, and
leaves a plain shot between two of them.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from typing import Protocol

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import PARALLAX
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.live_holds import LiveHolds
from immich_memories.analysis.dynamic.planned import Offer
from immich_memories.analysis.dynamic.speed_ramps import SpeedRamps
from immich_memories.analysis.dynamic.units import SHOT, Picture, Unit

__all__ = ["ShotEffect", "ShotEffects", "shot_effects"]


class ShotEffect(Protocol):
    """One kind of effect on a single shot."""

    def offers(self, cut: SettledCut) -> Iterable[Offer]:
        """Every shot of the cut this effect works on."""
        ...


class ShotEffects:
    """Chooses among the offers of every kind."""

    extra_pictures: tuple[str, ...] | None = None

    def __init__(self, kinds: Sequence[ShotEffect]) -> None:
        self._kinds = tuple(kinds)

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        planned = cut.planned
        # All kinds see the same allowance. Only the offers we keep spend it.
        room = cut.may_grow
        lengths = {shot.asset_id: shot.seconds for shot in cut.shots}
        for unit in _drawn(cut.seed, [o for kind in self._kinds for o in kind.offers(cut)]):
            if unit.key in cut.taken | planned.near() or planned.repeats(unit):
                continue
            extra = max(0.0, (unit.seconds or 0.0) - lengths[unit.key])
            if extra > room:
                continue
            room -= extra
            planned = planned.adding(unit)
            yield unit


def _drawn(seed: int, offers: Sequence[Offer]) -> list[Unit]:
    """The offers in the order the seed draws them, the heavier ones sooner."""
    whole: dict[str | None, float] = defaultdict(float)
    for offer in offers:
        whole[offer.unit.effect] += offer.weight

    def turn(offer: Offer) -> tuple[bool, float, str]:
        # Drawing without putting back, by weight (Efraimidis and Spirakis).
        effect, key = offer.unit.effect, offer.unit.key
        drawn = random.Random(f"{seed}|{effect}|{key}").random()
        # Two holds can be minutes apart and still be consecutive effects. Keep the star first.
        return offer.unit.pictures[0].starred, drawn ** (whole[effect] / offer.weight), key

    return [offer.unit for offer in sorted(offers, key=turn, reverse=True)]


def _alone(cut: SettledCut) -> Iterator[tuple[float, CutShot]]:
    busy = cut.taken | cut.planned.near()
    screens = cut.screens()
    at = 0.0
    for n, screen in enumerate(screens):
        shot = screen[0]
        if (
            0 < n < len(screens) - 1
            and not shot.slot
            and not shot.moving
            and shot.asset_id not in busy
        ):
            yield at, shot
        at += max(row.seconds for row in screen) - screen[-1].overlap_after


class _Parallax:
    def offers(self, cut: SettledCut) -> Iterator[Offer]:
        """Only open a photo when its place is still free, checking the stars first."""
        shown: list[float] = []
        for at, shot in sorted(_alone(cut), key=lambda pair: pair[1].favourite, reverse=True):
            if any(abs(at - when) < 40 for when in shown) or not cut.has_depth(shot.asset_id):
                continue
            shown.append(at)
            unit = Unit(
                SHOT,
                (Picture(shot.asset_id, starred=shot.favourite),),
                effect=PARALLAX,
                seconds=shot.seconds,
                options={"seed": random.Random(f"{cut.seed}|{shot.asset_id}").getrandbits(32)},
            )
            yield Offer(unit, 1.0)


def shot_effects(film: FilmContext) -> ShotEffects:
    """The eligible moves, before any originals are read."""
    kinds: list[ShotEffect] = [SpeedRamps(), LiveHolds()]
    if film.may_have(PARALLAX):
        kinds.append(_Parallax())
    return ShotEffects(kinds)
