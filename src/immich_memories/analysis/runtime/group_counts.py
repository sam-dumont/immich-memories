"""What the search for extra pictures came to, for the run's report."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.tracking.timing import active

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import DynamicPlan


def count_extra_pictures(found: Mapping[str, Any] | None, plan: DynamicPlan | None) -> None:
    """How many extra pictures there were, were used and stayed out; nothing without a search."""
    collected = active()
    if collected is None or found is None:
        return
    # A run can use two similar pictures that a wall would never put together.
    runs = [*found.get("person_runs", ()), found.get("faces", {})]
    usable = {row["asset_id"] for row in found["extras"]}
    usable.update(row["asset_id"] for row in found.get("of_themes", ()))
    usable.update(row["asset_id"] for run in runs for row in run.get("pictures", ()))
    burst = {row["asset_id"] for frames in found.get("bursts", {}).values() for row in frames}
    usable.update(burst)
    used = {
        row.asset_id
        for unit in (plan.units if plan is not None else ())
        for row in unit.pictures
        if row.role != "chosen" and row.asset_id not in unit.repeated and not row.options.get(SPARE)
    }
    collected.diagnostics["extra_pictures"] = {
        "usable": len(usable),
        "used": len(used),
        "refused": {reason: len(set(ids) - usable) for reason, ids in found["refused"].items()},
        "not_looked_at": len(set(found["not_looked_at"]) - usable),
    } | ({"burst": len(burst)} if burst else {})
