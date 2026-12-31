"""Estimate the extra wall time of the fitted film over a plain one of equal length."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import groupby
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import has_graphics_chip
from immich_memories.analysis.dynamic.fit import FittedFilm, fit_units
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.title_motion import title_estimate, title_length
from immich_memories.processing import memory_budget
from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    COLOUR,
    CROSSING,
    INSET,
    OPENING,
    PUNCH,
    WHIP,
)
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    LARGE,
    MOSAIC,
    ONE_PERSON,
    STILLS,
    WALL,
)
from immich_memories.processing.group_grids import INSET as INSET_RUN
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from collections.abc import Sequence

    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.analysis.dynamic.fit import OnScreen, Refused
    from immich_memories.analysis.dynamic.units import Unit
    from immich_memories.config.loader import Config

# Measured over a plain 1080p cut of the same length, on two and eighteen processors.
# Price groups and maps by their time on screen. Joins and ramps cost once per use.
# The whip came in 0.08 seconds under plain on the larger machine, within control noise.
EXTRA_SECONDS = {
    WHIP: (2.42, 0.0, None),
    PUNCH: (5.41, 0.22, None),
    COLOUR: (3.87, 0.46, None),
    CROSSING: (3.76, 0.42, None),
    INSET: (7.63, 0.84, None),
    CARRY_ON: (12.49, 0.47, None),
    OPENING: (33.94, 2.24, None),
    SPEED_RAMP: (28.19, 2.75, None),
    FACE_RUN: (47.23, 5.97, 10.2),
    CLOUD: (29.36, 3.81, 9.0),
    MOSAIC: (19.70, 2.68, 7.8),
    INSET_RUN: (47.72, 3.73, 8.4),
    LARGE: (18.17, 2.98, 7.8),
    ONE_PERSON: (12.68, 2.48, 5.4),
    WALL: (25.84, 3.38, 6.6),
    CAROUSEL: (49.48, 5.02, 11.4),
    STILLS: (24.86, 2.52, 6.6),
    ROUTE_ABOVE: (13.27, 3.41, 15.0),
    ROUTE_TILTED: (17.97, 5.72, 15.0),
}


@dataclass(frozen=True)
class RenderBudget:
    """One extra second per finished second, on the machine making the film."""

    seconds: float
    cpus: int
    pixels: float
    moving_titles: bool | None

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
    """Reserve time for the title cards in the same budget as the effects in the cut."""
    cpus = memory_budget.available_cpus()
    wide, high = canvas or (1920, 1080)
    pixels = max(1.0, wide * high / (1920 * 1080))
    left = cut.seconds + title_length(config, cut)
    motion = None
    estimate = title_estimate(config, cut)
    if estimate and cut.title_seconds is not None and not has_graphics_chip(config):
        # Only the two-core title measurement is available.
        cost = estimate * pixels * 2 / min(cpus, 18)
        motion = cost <= left
        if motion:
            left -= cost
    return RenderBudget(left, cpus, pixels, motion)
