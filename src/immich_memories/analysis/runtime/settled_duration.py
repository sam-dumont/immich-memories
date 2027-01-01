"""Fit an automatically sized film to the cut the editor could actually make."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.operations.storyboard import PLAN_FILE, storyboard_from_plan
from immich_memories.planning.auto_duration import DURATION_FROM_MATERIAL, DURATION_FROM_PRESET
from immich_memories.processing.editorial_timing import (
    bind_editorial_timeline,
    read_editorial_timeline,
)
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import DynamicPlan
    from immich_memories.analysis.runtime.composition import EditorialRunContext
    from immich_memories.analysis.runtime.source_route import EditorialSourcePlan
    from immich_memories.processing.editorial_timing import EditorialTimingPolicy


def automatic_cut_timing(
    plan: dict, projection: dict, policy: EditorialTimingPolicy | None, source: str | None
) -> tuple[dict | None, float]:
    """Bind the shots alone. A maker adding a wall must never change this binding."""
    if source not in {DURATION_FROM_MATERIAL, DURATION_FROM_PRESET} or policy is None:
        return None, 0.0
    original = plan.get("duration_realization")
    binding = plan.get("render_timing")
    if not original or not binding:
        return None, 0.0

    timeline = read_editorial_timeline(binding)
    seconds = storyboard_from_plan(plan, projection).film_seconds
    if not seconds or seconds >= timeline.target_duration:
        return binding, 0.0

    # The preview counted shared screens once, and already took off the joins and
    # what the opening and ending borrow. Don't take that time off the shots again.
    held = min(timeline.content_budget, original["selected_content_seconds"])
    net = max(0.0, seconds - timeline.title_budget)
    settled = replace(
        timeline,
        target_duration=seconds,
        content_budget=max(net, held),
        transition_budget=max(0.0, held - net),
        soft_max_duration=seconds if timeline.soft_max_duration is not None else None,
    )
    timing = bind_editorial_timeline(
        replace(policy, target_seconds=seconds), settled, binding["source_ids"]
    )
    return timing, timeline.target_duration - seconds


def fit_to_cut(
    projected: EditorialSourcePlan,
    plan: dict,
    context: EditorialRunContext,
    effects: DynamicPlan | None,
    timing: dict | None,
    projection: dict,
) -> EditorialSourcePlan:
    """Report what will play with the effects, while rendering from the base cut."""
    if timing is None or not projected.duration_realization:
        return projected
    seconds = timing["policy"]["target_seconds"]
    plan.update(target_seconds=seconds, render_timing=timing)
    preview = storyboard_from_plan(plan, projection, effects=effects)
    # Keep what selection was asked for. Automation still checks its original floor.
    realized = projected.duration_realization | {"settled_seconds": preview.film_seconds}
    plan["duration_realization"] = realized
    write_secret_file(context.artifact_dir / PLAN_FILE, json.dumps(plan, indent=2, default=str))
    return replace(projected, render_timing=timing, duration_realization=realized)
