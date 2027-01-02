"""The step itself: a settled cut in, a plan of units over it out.

The cut is chosen before this runs and stays as it is. A maker proposes units: a group or a run
names the photos of the cut that move into it and says how many beats its layout needs. A passage
stands between two shots and moves none. Each unit is checked on its own (`fit`), and one that
doesn't fit is left out. The photos on their own share their time once all the units fit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cache, partial
from itertools import chain
from typing import TYPE_CHECKING, Protocol

from immich_memories.analysis.dynamic.action_chain import action_chain
from immich_memories.analysis.dynamic.broken_run import broken_run
from immich_memories.analysis.dynamic.burst_passage import burst_passage
from immich_memories.analysis.dynamic.close_shots import CloseShots, close_shots
from immich_memories.analysis.dynamic.closing_collage import closing_collage
from immich_memories.analysis.dynamic.comes_back import comes_back
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import (
    CHAIN,
    Level,
    can_tilt_map,
    ceiling,
    is_4k,
    level_of,
    maps_can_follow,
)
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.day_run import day_run
from immich_memories.analysis.dynamic.face_passage import face_passage
from immich_memories.analysis.dynamic.face_wall import face_wall
from immich_memories.analysis.dynamic.fit import FittedFilm, fit_units
from immich_memories.analysis.dynamic.found_joins import found_joins
from immich_memories.analysis.dynamic.many_pictures import many_pictures
from immich_memories.analysis.dynamic.pace import paced
from immich_memories.analysis.dynamic.passages import (
    PASSAGE_KINDS,
    arranged,
    themed_passages,
)
from immich_memories.analysis.dynamic.planned import PlannedEffects
from immich_memories.analysis.dynamic.render_budget import RenderBudget, budget_for
from immich_memories.analysis.dynamic.route_passages import route_passages
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.shot_effects import ShotEffects, shot_effects
from immich_memories.analysis.dynamic.split_pair import split_pair
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import (
    ABOUT_OUTING,
    JOIN,
    DynamicPlan,
    Passage,
    Unit,
    stored_unit,
)
from immich_memories.analysis.dynamic.unready import is_ready
from immich_memories.analysis.structure.group_material import SCENERY, THEMES, GroupMaterial
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import BURST, ONE_PERSON
from immich_memories.processing.render_worker_abilities import (
    WorkerAbilities,
    draws_effects,
    say_it_draws_none,
    worker_abilities,
)
from immich_memories.route_map.facts import surfaces_along
from immich_memories.route_map.names_on_route import route_stops

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

__all__ = [
    "DynamicStep",
    "MakerBuilder",
    "UnitMaker",
    "film_seed",
    "production_step",
]

logger = logging.getLogger(__name__)


class UnitMaker(Protocol):
    """Makes one family of units: effects on shots, groups, runs or joins.

    A pure function of the cut: the same cut gives the same units. The cut is read-only all the
    way down; `cut.taken` holds the pictures the makers before this one used, and `cut.planned` the
    effects they planned. Starred photos should stay shots: a group that takes one marks it
    (`Picture.starred`), or it is refused.

    Units come best first. A layout that may not fit is followed by the ones to fall back on,
    with fewer of the same pictures: the first that fits takes them, and the rest are dropped.
    """

    @property
    def extra_pictures(self) -> Collection[str] | None:
        """None when this family shows pictures of the cut only. Otherwise the film looks for
        extra ones (`cut.material`), these ids first: pictures the family has in mind itself,
        often none. Only those the film's checks let through may be in a unit."""
        ...

    def units(self, cut: SettledCut) -> Iterable[Unit]:
        """The units this family adds; none is a fine answer."""
        ...


# Builds a maker for one film, or None when it has nothing to do there.
MakerBuilder = Callable[[FilmContext], UnitMaker | None]


def film_seed(film: FilmContext) -> int:
    """The same number for the same kind of film, dates and people, whatever pictures it holds."""
    about = [
        film.product,
        [[span.start.isoformat(), span.end.isoformat()] for span in film.date_ranges],
        sorted(film.people),
    ]
    text = json.dumps(about, ensure_ascii=False, separators=(",", ":"))
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:6])


@dataclass(frozen=True, slots=True)
class _Planned:
    """The film so far: its units, and how many were left out or could not be made."""

    film: FittedFilm
    kept: list[Unit]
    left_out: int
    failed: int


@dataclass(frozen=True, slots=True)
class DynamicStep:
    """The makers a film may use, its seed, what its groups can be made of, and the most its
    effects may take: a unit that takes more, in a film of this size, is not planned."""

    seed: int
    makers: tuple[UnitMaker, ...] = ()
    material: GroupMaterial = GroupMaterial()
    ceiling: Callable[[], Level] | None = None
    # The film's shape, for the groups of its passages; without one it has no passage.
    orientation: str | None = None
    in_4k: bool = False
    # How much longer the film may get (`FilmContext.may_grow`).
    may_grow: float = math.inf
    # The makers asked before the film stops at a subject: what they plan keeps its place and its
    # time, and the subjects get what is left.
    first: tuple[UnitMaker, ...] = ()
    budget: Callable[[SettledCut], RenderBudget] | None = None
    worker: WorkerAbilities | None = None

    @property
    def extra_pictures(self) -> tuple[str, ...] | None:
        """The extra pictures the makers have in mind; None when none of them uses any."""
        asked = map(_in_mind, (*self.first, *self.makers))
        named = [ids for ids in asked if ids is not None]
        return tuple(sorted(set(chain.from_iterable(named)))) if named else None

    @property
    def looks_for(self) -> frozenset[str]:
        """What a film looks for among its extra pictures beside its groups: the runs through time
        it may have, and its subjects once they are ready."""
        runs = {run for run in (FACE_RUN, ONE_PERSON) if self._drawn_here(run)}
        return frozenset(runs | ({THEMES} if is_ready(THEMES) else set()))

    def plan(self, cut: SettledCut) -> DynamicPlan:
        """The units that fit this cut, and what they change around them."""
        cut = replace(
            cut, seed=self.seed, beat_seconds=PLANNED_BEAT_SECONDS, may_grow=self.may_grow
        )
        budget = self.budget(cut) if self.budget else None
        before = self._with(self.first, cut, [], budget)
        passages, themed = self._passages(cut, before.kept, budget)
        cut = arranged(cut, passages)
        after = self._with(self.makers, cut, [*before.kept, *themed], budget)
        if left_out := before.left_out + after.left_out:
            logger.info("%d proposed effects don't fit this film", left_out)
        if failed := before.failed + after.failed:
            logger.warning(
                "%d kinds of effects could not be planned; the film goes without", failed
            )
        film = after.film
        units = tuple(row.unit for row in film.effects)
        lengths = film.lengths
        # A film about its outing keeps every shot at its own length (Room.can_give).
        if not any(unit.options.get(ABOUT_OUTING) for unit in units):
            # Keep the seconds paid by one run inside it when the other photos share their time.
            taken = cut.taken | _taken_by(units)
            if not self.may_grow:
                taken |= {key for unit in units for key in unit.options.get("photo_run", ())}
            lengths = paced(replace(cut, taken=taken), lengths)
        return DynamicPlan(
            units,
            self.seed,
            PLANNED_BEAT_SECONDS,
            lengths,
            passages=passages,
            may_grow=self.may_grow,
        )

    def _with(
        self,
        makers: Iterable[UnitMaker],
        cut: SettledCut,
        kept: list[Unit],
        budget: RenderBudget | None,
    ) -> _Planned:
        """What these makers add to the units the film already has."""
        film = fit_units(cut, kept, PLANNED_BEAT_SECONDS)
        initial = kept
        offered: list[Unit] = []
        failed = left_out = 0
        for maker in makers:
            try:
                # A shot may only take time left after all earlier effects, never a photo's time.
                known = cut
                if isinstance(maker, ShotEffects):
                    remaining = max(0.0, film.most_extra - film.extra)
                    known = replace(cut, may_grow=min(cut.may_grow, remaining))
                made = self._made(maker, known, kept)
                film = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=made)
                offered.extend(made)
            except Exception:  # WHY: a maker with a bug costs the film its own units, no more
                logger.debug("A maker of effects failed", exc_info=True)
                failed += 1
                continue
            stand = [replace(row.unit, beats=None) for row in film.effects]
            swallowed = sum(unit.kind == JOIN and unit not in stand for unit in kept)
            if swallowed:
                logger.info("%d joins gave way to a group with both their shots", swallowed)
            left_out += film.left_out - swallowed
            kept = [unit for unit in (*kept, *made) if unit in stand]
        # Only now do we know what later makers can add. A cheap group from the
        # last maker may show more new pictures than the first maker's offer.
        if budget and not budget.fits(film, cut):
            film = budget.fit(cut, initial, offered)
            stand = [replace(row.unit, beats=None) for row in film.effects]
            kept = [unit for unit in (*initial, *offered) if unit in stand]
            left_out = film.left_out
        return _Planned(film, kept, left_out, failed)

    def _passages(
        self, cut: SettledCut, kept: Sequence[Unit], budget: RenderBudget | None
    ) -> tuple[tuple[Passage, ...], tuple[Unit, ...]]:
        if not self.material.themes:
            return (), ()
        try:
            passages, units = themed_passages(
                replace(cut, material=self.material.beside_the_faces(), taken=_taken_by(kept)),
                self.orientation,
                [kind for kind in PASSAGE_KINDS if self._drawn_here(kind)],
                kept,
            )
            if budget and units:
                trial = fit_units(arranged(cut, passages), [*kept, *units], PLANNED_BEAT_SECONDS)
                if not budget.fits(trial, cut):
                    return (), ()
            return passages, units
        except Exception:  # WHY: a film without passages runs by date, as it does with none found
            logger.warning("The film's subjects could not be placed; it runs by date")
            logger.debug("Placing the passages failed", exc_info=True)
            return (), ()

    def _made(self, maker: UnitMaker, cut: SettledCut, kept: Sequence[Unit]) -> list[Unit]:
        """What a maker proposes, knowing what those before it planned."""
        taken = _taken_by(kept)
        known = replace(
            cut,
            taken=taken,
            planned=PlannedEffects.of([shot.asset_id for shot in cut.shots], kept),
            material=self.material.without(taken),
        )
        return [
            stored_unit(replace(unit, beats=None))
            for unit in maker.units(known)
            if self._drawn_here(unit.effect) and _may_show(unit, self.material, maker)
        ]

    def _drawn_here(self, effect: str | None) -> bool:
        if self.worker and effect and not self.worker.draws(effect):
            return False
        return self.ceiling is None or level_of(effect, in_4k=self.in_4k) <= self.ceiling()


def _taken_by(units: Collection[Unit]) -> frozenset[str]:
    """The pictures no other unit may touch: the units' own, and the two shots a map goes between."""
    own = {key for unit in units for key in (*unit.chosen, *unit.added)}
    return frozenset(own | {key for unit in units for key in unit.beside if key is not None})


def _in_mind(maker: UnitMaker) -> Collection[str] | None:
    try:
        return maker.extra_pictures
    except Exception:  # WHY: a maker that can't say shows the cut's own pictures, no more
        logger.warning("A kind of effect could not say which pictures it needs")
        logger.debug("A maker of effects failed when asked for its pictures", exc_info=True)
        return None


def _chain_videos(unit: Unit, material: GroupMaterial) -> bool:
    """A single favourite can peak in movement. A chain of sounds needs a sound in each."""
    if len(unit.extra) == 1:
        return any(row.starred and row.asset_id == unit.extra[0] for row in material.videos)
    return set(unit.extra) <= {row.asset_id for row in material.videos if row.sound}


def _may_show(unit: Unit, material: GroupMaterial, maker: UnitMaker) -> bool:
    """Whether every extra picture of a unit passed the film's checks, with one picture of
    empty scenery at most in a film about a person."""
    if unit.effect == ONE_PERSON and material.of_one_person_run(unit.extra):
        # Many pictures of one person, which passed the same checks.
        return True
    if unit.effect == FACE_RUN and material.of_the_faces(unit.extra):
        return True
    if unit.effect == CHAIN:
        return _chain_videos(unit, material)
    if unit.effect == BURST:
        # Another frame of this burst may look too like the shot for a wall.
        return set(unit.extra) <= {row.asset_id for row in material.bursts.get(unit.key, ())}
    if isinstance(maker, CloseShots):
        return set(unit.extra) <= {row.asset_id for row in material.things}
    who = {extra.asset_id: extra.who for extra in material.extras}
    refused = [material.why_not(k) or "only in its theme" for k in unit.added if k not in who]
    if not refused and sum(who[key] == SCENERY for key in unit.added) <= 1:
        return True
    logger.debug("A unit has extra pictures it may not show: %s", refused or SCENERY)
    return False


# Reserve the closing shot before the other groups. A join never stands beside a map or a group's
# own shots. Single-shot effects keep away from all of it. An existing pair can slide together
# with whatever time is still free.
_MAKERS: tuple[MakerBuilder, ...] = (
    closing_collage,
    face_passage,
    face_wall,
    burst_passage,
    comes_back,
    day_run,
    close_shots,
    many_pictures,
    action_chain,
    broken_run,
    found_joins,
    shared_joins,
    shot_effects,
    split_pair,
)


# A map stands between two shots of its outing that follow each other by date, so it has its place
# before any shot moves to its subject. Few films have one, and a film has other subjects.
_FIRST: tuple[MakerBuilder, ...] = (route_passages,)


def production_step(config: Config, film: FilmContext) -> DynamicStep | None:
    """The step for this film; None when effects are off, or when a render worker that draws none
    makes the film."""
    if not draws_effects(config):
        if config.effects.enabled:
            say_it_draws_none()
        return None
    # Asked once, and only for a film that has an effect to choose.
    most = cache(lambda: ceiling(config, film.canvas))
    film = replace(
        film,
        ceiling=most,
        surfaces=partial(surfaces_along, config=config),
        route_stops=partial(route_stops, config=config),
        maps_can_follow=partial(maps_can_follow, config),
        can_tilt_map=cache(lambda: can_tilt_map(config)),
        worker=worker_abilities(config.render) if config.render.enabled else None,
    )

    def built(builders: Iterable[MakerBuilder]) -> tuple[UnitMaker, ...]:
        makers = (_built(build, film) for build in builders)
        return tuple(maker for maker in makers if maker is not None)

    return DynamicStep(
        film_seed(film),
        built(_MAKERS),
        first=built(_FIRST),
        worker=film.worker,
        budget=partial(budget_for, config, film.canvas) if config.effects.level == "auto" else None,
        ceiling=most,
        orientation=film.orientation,
        may_grow=film.may_grow,
        in_4k=film.canvas is not None and is_4k(film.canvas),
    )


def _built(build: MakerBuilder, film: FilmContext) -> UnitMaker | None:
    try:
        return build(film)
    except Exception:  # WHY: what one maker can't read costs the film that maker alone
        logger.warning("A kind of effect could not be prepared; the film goes without it")
        logger.debug("A maker of effects could not be built", exc_info=True)
        return None
