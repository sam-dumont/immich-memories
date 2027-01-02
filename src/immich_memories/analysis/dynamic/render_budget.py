"""Estimate the extra wall time of the fitted film over a plain one of equal length."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import groupby
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import EXTRA_SECONDS
from immich_memories.analysis.dynamic.fit import FittedFilm, fit_units
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.title_motion import title_length
from immich_memories.processing import memory_budget

if TYPE_CHECKING:
    from collections.abc import Sequence

    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.analysis.dynamic.fit import OnScreen, Refused
    from immich_memories.analysis.dynamic.units import Unit
    from immich_memories.config.loader import Config


@dataclass(frozen=True)
class RenderBudget:
    """One extra second per finished second, on the machine making the film."""

    seconds: float
    cpus: int
    pixels: float

    def _cost(self, row: OnScreen) -> float:
        sample = EXTRA_SECONDS.get(row.unit.effect or "")
        if sample is None:
            return 0.0
        small, large, duration = sample
        # Interpolate by inverse CPU capacity. A container sees its quota and affinity.
        share = (1 / min(18, self.cpus) - 1 / 18) / (1 / 2 - 1 / 18)
        seconds = large + (small - large) * share
        return seconds if duration is None else seconds * row.seconds / duration

    def fits(self, film: FittedFilm) -> bool:
        """Charge only units that survived fitting, including any growth they paid for."""
        return self.pixels * sum(map(self._cost, film.effects)) <= self.seconds + film.extra

    def fit(self, cut: SettledCut, kept: Sequence[Unit], proposed: Sequence[Unit]) -> FittedFilm:
        """Try the whole maker first. When over time, retry in its order of preference."""
        film = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=proposed)
        if self.fits(film):
            return film
        film = fit_units(cut, kept, PLANNED_BEAT_SECONDS)
        accepted: list[Unit] = []
        refused: list[Refused] = []
        # A returning map only fits as a whole. A single piece would never reach the finish.
        for _, group in groupby(proposed, key=_proposal):
            units = list(group)
            trial = [*accepted, *units]
            candidate = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=trial)
            if self.fits(candidate):
                accepted = trial
                film = candidate
            else:
                refused.extend((unit, "Over the estimated render time") for unit in units)
        return replace(film, refused=film.refused + tuple(refused))


def _proposal(unit: Unit) -> object:
    if "piece" in unit.options:
        return unit.options["day"], unit.options["seed"]
    return unit


def budget_for(config: Config, canvas: tuple[int, int] | None, cut: SettledCut) -> RenderBudget:
    """Count the title cards in the length of the finished film."""
    cpus = memory_budget.available_cpus()
    wide, high = canvas or (1920, 1080)
    pixels = max(1.0, wide * high / (1920 * 1080))
    left = cut.seconds + title_length(config, cut)
    return RenderBudget(left, cpus, pixels)
