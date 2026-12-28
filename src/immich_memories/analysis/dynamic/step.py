"""The step itself: a settled cut in, a plan of units over it out.

The cut is chosen before this runs and stays as it is. A maker proposes units: a group or a run
names the photos of the cut that move into it and says how many beats its layout needs. Each
unit is checked on its own (`fit`), and one that doesn't fit is left out. A film
without anything to make has an empty plan, and every shot plays plainly.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from functools import cache
from itertools import chain
from typing import TYPE_CHECKING, Protocol

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import allowance, is_heavy, runs_on
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.face_passage import face_passage
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.found_joins import found_joins
from immich_memories.analysis.dynamic.many_pictures import many_pictures
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import JOIN, DynamicPlan, Unit, stored_unit
from immich_memories.analysis.structure.group_material import SCENERY, GroupMaterial
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import ONE_PERSON

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.cost import Machine
    from immich_memories.config.loader import Config
    from immich_memories.config.models.effects import EffectsConfig

__all__ = [
    "DynamicStep",
    "MakerBuilder",
    "UnitMaker",
    "allowed",
    "film_seed",
    "production_step",
    "switched_on",
]

logger = logging.getLogger(__name__)


class UnitMaker(Protocol):
    """Makes one family of units: effects on shots, groups, runs or joins.

    A pure function of the cut: the same cut gives the same units. The cut is read-only all the
    way down, and `cut.taken` holds what the makers before this one used. Starred photos should
    stay shots: a group that takes one marks it (`Picture.starred`), or it is refused.

    Units come best first. A layout that may not fit is followed by the ones to fall back on,
    with fewer of the same pictures: the first that fits takes them, and the rest are dropped.
    """

    @property
    def switch(self) -> str | None:
        """The `effects.<switch>` that turns this family off; None follows `effects.enabled`."""
        ...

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
class DynamicStep:
    """The makers a film may use, its seed, what its groups can be made of, and the machine its
    effects are chosen for: a unit that is too heavy there is not planned."""

    seed: int
    makers: tuple[UnitMaker, ...] = ()
    material: GroupMaterial = GroupMaterial()
    machine: Callable[[], Machine] | None = None

    @property
    def extra_pictures(self) -> tuple[str, ...] | None:
        """The extra pictures the makers have in mind; None when none of them uses any."""
        asked = map(_in_mind, self.makers)
        named = [ids for ids in asked if ids is not None]
        return tuple(sorted(set(chain.from_iterable(named)))) if named else None

    def plan(self, cut: SettledCut) -> DynamicPlan:
        """The units that fit this cut, and what they change around them."""
        cut = replace(cut, seed=self.seed, beat_seconds=PLANNED_BEAT_SECONDS)
        kept: list[Unit] = []
        film = fit_units(cut, (), PLANNED_BEAT_SECONDS)
        failed = left_out = 0
        for maker in self.makers:
            taken = frozenset(row.asset_id for unit in kept for row in unit.pictures)
            try:
                made = [
                    stored_unit(replace(unit, switch=unit.switch or maker.switch, beats=None))
                    for unit in maker.units(
                        replace(cut, taken=taken, material=self.material.without(taken))
                    )
                    if self._runs(unit) and _may_show(unit, self.material)
                ]
                film = fit_units(cut, kept, PLANNED_BEAT_SECONDS, proposed=made)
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
        if left_out:
            logger.info("%d proposed effects don't fit this film", left_out)
        if failed:
            logger.warning(
                "%d kinds of effects could not be planned; the film goes without", failed
            )
        return DynamicPlan(
            tuple(row.unit for row in film.effects),
            self.seed,
            PLANNED_BEAT_SECONDS,
            film.lengths,
            self.machine() if self.machine and film.effects else None,
        )

    def _runs(self, unit: Unit) -> bool:
        return self.machine is None or runs_on(unit.effect, self.machine())


def _in_mind(maker: UnitMaker) -> Collection[str] | None:
    try:
        return maker.extra_pictures
    except Exception:  # WHY: a maker that can't say shows the cut's own pictures, no more
        logger.warning("A kind of effect could not say which pictures it needs")
        logger.debug("A maker of effects failed when asked for its pictures", exc_info=True)
        return None


def _may_show(unit: Unit, material: GroupMaterial) -> bool:
    """Whether every extra picture of a unit passed the film's checks, with one picture of
    empty scenery at most in a film about a person."""
    if unit.effect == ONE_PERSON and material.of_one_person_run(unit.extra):
        # Many pictures of one person, which passed the same checks.
        return True
    if unit.effect == FACE_RUN and material.of_the_faces(unit.extra):
        return True
    refused = [why for key in unit.extra if (why := material.why_not(key))]
    who = {extra.asset_id: extra.who for extra in material.extras}
    if not refused and sum(who[key] == SCENERY for key in unit.extra) <= 1:
        return True
    logger.debug("A unit has extra pictures it may not show: %s", refused or SCENERY)
    return False


# The makers of this version, asked in this order. The run of faces comes first: it has one place it
# can end in. A join never stands beside a group's own shots.
_MAKERS: tuple[MakerBuilder, ...] = (face_passage, many_pictures, found_joins, shared_joins)


def switched_on(effects: EffectsConfig, switch: str | None) -> bool:
    """Whether the settings allow a unit or maker with this switch."""
    # A switch only a later version knows is off: this one can't tell what it would allow.
    allowed = {None: True, "combinations": effects.combinations, "heavy": effects.heavy}
    return effects.enabled and allowed.get(switch, False)


def allowed(effects: EffectsConfig, unit: Unit) -> bool:
    """Whether the settings still allow a planned unit. The tier doesn't matter any more: a saved
    film keeps its effects."""
    if not effects.heavy and is_heavy(unit.effect):
        return False
    return switched_on(effects, unit.switch)


def production_step(config: Config, film: FilmContext) -> DynamicStep | None:
    """The step for this film with the makers its settings allow; None when effects are off, or
    when a render worker makes the film."""
    if not config.effects.enabled:
        return None
    if config.render.enabled:
        logger.warning("A render worker draws no effects yet: the film shows its shots plainly")
        return None
    # Asked once, and only for a film that has an effect to choose.
    machine = cache(lambda: allowance(config))
    film = replace(film, machine=machine)
    built = (_built(build, film) for build in _MAKERS)
    makers = tuple(m for m in built if m is not None and switched_on(config.effects, m.switch))
    return DynamicStep(film_seed(film), makers, machine=machine)


def _built(build: MakerBuilder, film: FilmContext) -> UnitMaker | None:
    try:
        return build(film)
    except Exception:  # WHY: what one maker can't read costs the film that maker alone
        logger.warning("A kind of effect could not be prepared; the film goes without it")
        logger.debug("A maker of effects could not be built", exc_info=True)
        return None
