"""The cut selection made, as the film plays it and as the effects read it."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.film.photo_pace import photo_seconds_of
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
    from immich_memories.analysis.runtime.backend import ProductionPostCardBackend
    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config

__all__ = ["projected_cut", "settled_with_looks"]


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
        look_of=backend.look_of,
        described=backend.described,
        walks=walks,
        action_of=actions,
        photo_of=photo_of,
        download_original=backend.download_original,
    )
