"""Estimate what effects add to the time it takes to generate the original cut."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import groupby
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import EXTRA_SECONDS, allowed, is_4k
from immich_memories.analysis.dynamic.fit import FittedFilm, fit_units
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.title_motion import title_length
from immich_memories.processing import memory_budget
from immich_memories.processing.drawn_joins import OPENING
from immich_memories.processing.group_grids import KINDS
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from collections.abc import Sequence

    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.analysis.dynamic.fit import OnScreen, Refused
    from immich_memories.analysis.dynamic.units import Unit
    from immich_memories.config.loader import Config


# These two peaked near 1.5 GB on top of the rest of the process.
NEEDS_MEMORY = {OPENING, ROUTE_TILTED}
MEMORY_FLOOR = 4 * 2**30
_MAPS = {ROUTE_ABOVE, ROUTE_TILTED}


def _estimate(cpus: int, small: float, large: float) -> float:
    # Interpolate both estimates by inverse CPU capacity, including container limits.
    share = (1 / min(18, cpus) - 1 / 18) / (1 / 2 - 1 / 18)
    return large + (small - large) * share


def _plain_rate(cpus: int) -> float:
    # Prepared NAS and warm Mac, one-minute Basic films (better/measured.md).
    return _estimate(cpus, 420, 48) / 60


def memory_limit(config: Config) -> int | None:
    """Only the machine doing the drawing can supply its memory limit."""
    memory = None if config.render.enabled else memory_budget.memory_budget()
    return memory.size if memory else None


def units_for_replay(config: Config, canvas: tuple[int, int], units: Sequence[Unit]) -> list[Unit]:
    """Apply the current level and recheck Auto on the renderer with its own memory."""
    in_4k = is_4k(canvas)
    wanted = [unit for unit in units if allowed(config.effects, unit.effect, in_4k=in_4k)]
    memory = memory_limit(config) if config.effects.level == "auto" else None
    if memory is None:
        return wanted
    too_large = set() if memory_budget.holds_a_group(canvas, memory) else set(KINDS)
    if memory < MEMORY_FLOOR:
        too_large.update(NEEDS_MEMORY)
    return [unit for unit in wanted if unit.effect not in too_large]


@dataclass(frozen=True)
class Estimate:
    """Extra seconds of generation. Maps have their own account, with no time cap."""

    effects: float
    maps: float


@dataclass(frozen=True)
class RenderBudget:
    """The exclusive time limit for all effects apart from route maps."""

    seconds: float
    cpus: int
    pixels: float
    memory: int | None = None

    def _too_large(self, unit: Unit) -> bool:
        return (
            self.memory is not None and self.memory < MEMORY_FLOOR and unit.effect in NEEDS_MEMORY
        )

    def _cost(self, row: OnScreen) -> float:
        sample = EXTRA_SECONDS.get(row.unit.effect or "")
        if sample is None:
            return 0.0
        small, large, duration = sample
        seconds = _estimate(self.cpus, small, large) * self.pixels
        return seconds if duration is None else seconds * row.seconds / duration

    def estimate(self, film: FittedFilm, cut: SettledCut | None = None) -> Estimate:
        """Sum the full cost of every fitted unit, counting each piece of a map."""
        effects = maps = mapped = 0.0
        routes = []
        rows = film.effects
        for row in rows:
            if row.unit.effect in _MAPS:
                routes.append(row.unit)
                mapped += row.seconds
                maps += self._cost(row)
            else:
                effects += self._cost(row)
        # Benchmarks compare equal lengths. Charge any new footage at the plain
        # rate too, keeping the seconds a map alone added on the map's account.
        growth = max(0.0, film.extra)
        # Without the original cut we only know how long the maps play.
        map_growth = growth if routes and len(routes) == len(rows) else min(growth, mapped)
        if routes and len(routes) < len(rows) and growth and cut is not None:
            alone = fit_units(cut, routes, PLANNED_BEAT_SECONDS)
            map_growth = min(growth, max(0.0, alone.extra))
        rate = _plain_rate(self.cpus)
        return Estimate(effects + (growth - map_growth) * rate, maps + map_growth * rate)

    def fits(self, film: FittedFilm, cut: SettledCut | None = None) -> bool:
        """Neither maps nor film growth can buy time for another effect."""
        if any(self._too_large(row.unit) for row in film.effects):
            return False
        cost = self.estimate(film, cut).effects
        return cost == 0 or cost < self.seconds

    def fit(self, cut: SettledCut, kept: Sequence[Unit], proposed: Sequence[Unit]) -> FittedFilm:
        """Preserve the makers' choices when affordable. Otherwise buy new pictures first."""
        film = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=proposed)
        if self.fits(film, cut):
            return film
        film = fit_units(cut, kept, PLANNED_BEAT_SECONDS)
        accepted: list[Unit] = []
        refused: list[Refused] = []
        # A returning map only fits as a whole. A single piece would never reach the finish.
        for units in self._preferred(cut, kept, proposed):
            if any(map(self._too_large, units)):
                refused.extend((unit, "Not enough memory on this machine") for unit in units)
                continue
            trial = [*accepted, *units]
            candidate = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=trial)
            if self.fits(candidate, cut):
                accepted = trial
                film = candidate
            else:
                refused.extend((unit, "Over the estimated render time") for unit in units)
        return replace(film, refused=film.refused + tuple(refused))

    def _preferred(
        self, cut: SettledCut, kept: Sequence[Unit], proposed: Sequence[Unit]
    ) -> list[list[Unit]]:
        shown = {shot.asset_id for shot in cut.shots}
        shown.update(key for unit in kept for key in unit.extra)
        base = fit_units(cut, kept, PLANNED_BEAT_SECONDS)
        cost = self.estimate(base, cut).effects

        def yield_per_second(units: list[Unit]) -> float:
            if units[0].effect in _MAPS:
                return math.inf
            if not any(unit.extra for unit in units):
                return 0.0
            trial = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=units)
            fresh = {key for row in trial.effects for key in row.unit.extra} - shown
            if not fresh:
                return 0.0
            seconds = self.estimate(trial, cut).effects - cost
            return len(fresh) / seconds if seconds > 0 else math.inf

        # Stable ties keep the seed's preference. Fitting refuses a second use of
        # an extra. The ratio only sets order, never the price we charge above.
        groups = [list(group) for _, group in groupby(proposed, key=_proposal)]
        return sorted(groups, key=yield_per_second, reverse=True)


def _proposal(unit: Unit) -> object:
    if "piece" in unit.options:
        return unit.options["day"], unit.options["seed"]
    return unit


def budget_for(config: Config, canvas: tuple[int, int] | None, cut: SettledCut) -> RenderBudget:
    """Use a fifth of the plain cut's estimated generation time, including title cards."""
    # Workers don't report CPU or memory limits. Use the small machine for both times.
    cpus = 2 if config.render.enabled else memory_budget.available_cpus()
    wide, high = canvas or (1920, 1080)
    pixels = max(1.0, wide * high / (1920 * 1080))
    plain = (cut.seconds + title_length(config, cut)) * _plain_rate(cpus)
    return RenderBudget(plain / 5, cpus, pixels, memory_limit(config))
