"""The time a film's groups need, for selection to leave free before it shortens the photos.

A group is paid by the photos that move into it and by the few percent a film may run over. A film
of short photos has less of both, and its groups would go. So they get their time first.
"""

from __future__ import annotations

from immich_memories.analysis.dynamic.timing import MOST_EXTRA_SHARE, planned_seconds
from immich_memories.analysis.dynamic.units import GROUP, RUN, DynamicPlan

__all__ = ["seconds_for_groups"]


def seconds_for_groups(plan: DynamicPlan, cut_seconds: float, shortest_photo: float) -> float:
    """What the groups of this plan need besides, in a cut whose photos may get this short."""
    needed = sum(
        planned_seconds(unit.beats, plan.beat_seconds) - len(unit.chosen) * shortest_photo
        for unit in plan.units
        if unit.kind in {GROUP, RUN}
    )
    # The cut gets shorter by what is left free, and so does its share.
    share = cut_seconds * MOST_EXTRA_SHARE
    return max(0.0, (needed - share) / (1 - MOST_EXTRA_SHARE))
