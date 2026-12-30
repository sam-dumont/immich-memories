"""The groups a cut's film shows, for the places that show the cut picture by picture."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from immich_memories.analysis.dynamic.many_pictures import SPARE
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.units import GROUP, DynamicPlan, Unit

__all__ = ["GroupInCut", "effects_in_cut", "groups_in_cut"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class GroupInCut:
    """One group: the shots of the cut it is built around, and the pictures only it shows."""

    shots: tuple[str, ...]
    extra: tuple[str, ...]


def effects_in_cut(attempt_dir: Path) -> DynamicPlan | None:
    """The plan kept for this cut's film; None when it has none, or one that can't be read."""
    try:
        return read_dynamic_plan(attempt_dir)
    except (OSError, ValueError):
        logger.debug("The dynamic plan could not be read", exc_info=True)
        return None


def groups_in_cut(attempt_dir: Path) -> tuple[GroupInCut, ...]:
    """The groups planned for this cut, none when it kept no plan or one that can't be read."""
    plan = effects_in_cut(attempt_dir)
    if plan is None:
        return ()
    return tuple(GroupInCut(u.chosen, _shown_extras(u)) for u in plan.units if u.kind == GROUP)


def _shown_extras(unit: Unit) -> tuple[str, ...]:
    """The extra pictures without the spare ones, which only stand in for a lost one."""
    return tuple(
        r.asset_id for r in unit.pictures if r.role != "chosen" and not r.options.get(SPARE)
    )
