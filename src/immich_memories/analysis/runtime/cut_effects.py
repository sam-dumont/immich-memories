"""The effects of a cut selection made: for the film it becomes, and for one that is only tried."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.film.photo_pace import GROUP_SECONDS, photo_seconds_of
from immich_memories.analysis.runtime.settled_cut import settled_cut
from immich_memories.analysis.runtime.source_route import (
    EditorialSourcePlan,
    project_source_rendering,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from immich_memories.analysis.clips.peak_action import Action
    from immich_memories.analysis.clips.shot_actions import ShotPart
    from immich_memories.analysis.clips.walk_readings import WalkReadings
    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.analysis.dynamic.opening_finder import OpenedPhoto
    from immich_memories.analysis.dynamic.units import DynamicPlan
    from immich_memories.analysis.runtime.backend import ProductionPostCardBackend
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config

__all__ = ["effects_of", "projected_cut", "settled_with_looks"]

logger = logging.getLogger(__name__)


def projected_cut(
    result: Any,
    candidates: Any,
    *,
    config: Config,
    backend: ProductionPostCardBackend,
    include_live_photos: bool,
) -> EditorialSourcePlan:
    """The chosen shots at the lengths the render will play."""
    return replace(
        project_source_rendering(
            result.plan["carriers"],
            candidates,
            config=config,
            include_live_photos=include_live_photos,
            companion_assets=backend.last_companion_assets,
            clock_offsets=backend.clock_offsets_provider,
        ),
        render_timing=result.plan.get("render_timing"),
        duration_realization=result.plan.get("duration_realization"),
    )


def settled_with_looks(
    result: Any,
    projected: EditorialSourcePlan,
    config: Config,
    backend: ProductionPostCardBackend,
    walks: WalkReadings | None = None,
    actions: Callable[[ShotPart], Action | None] = lambda _part: None,
    photo_of: Callable[[Asset], OpenedPhoto | None] = lambda _asset: None,
) -> SettledCut:
    """That cut as the effects read it."""
    return settled_cut(
        result.plan["carriers"],
        projected,
        photo_seconds_of(result.plan, config.photos.duration),
        backend.look_of,
        backend.described,
        walks,
        result.plan.get(GROUP_SECONDS, 0.0),
        actions,
        photo_of,
    )


def effects_of(
    result: Any,
    candidates: Any,
    *,
    config: Config,
    backend: ProductionPostCardBackend,
    include_live_photos: bool,
) -> tuple[DynamicPlan, float] | None:
    """The effects a cut would get and its seconds, before it is the film's; None without any."""
    if not result.plan.get("render_timing"):
        return None
    try:
        step = backend.dynamic_step(result)
        if step is None:
            return None
        projected = projected_cut(
            result,
            candidates,
            config=config,
            backend=backend,
            include_live_photos=include_live_photos,
        )
        # Nobody asks who walks or runs in its videos, or for an opening in its photos: neither a join nor a change of speed takes time
        # from a group.
        cut = settled_with_looks(result, projected, config, backend)
        return step.plan(cut), cut.seconds
    except Exception:  # WHY: a film whose groups can't be counted is still a film
        logger.warning("The film's groups could not be counted before its photos were shortened")
        logger.debug("Planning the first cut's effects failed", exc_info=True)
        return None
