"""What the search for extra pictures came to, for the run's report."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from immich_memories.tracking.timing import active

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import DynamicPlan


def count_extra_pictures(found: Mapping[str, Any] | None, plan: DynamicPlan | None) -> None:
    """How many extra pictures there were, were used and stayed out; nothing without a search."""
    collected = active()
    if collected is None or found is None:
        return
    collected.diagnostics["extra_pictures"] = {
        "usable": len(found["extras"]),
        "used": sum(len(unit.extra) for unit in plan.units) if plan is not None else 0,
        "refused": {reason: len(ids) for reason, ids in found["refused"].items()},
        "not_looked_at": len(found["not_looked_at"]),
    }
