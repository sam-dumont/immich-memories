"""Whether a render joins its shots and cards through the film's own pictures.

It is part of a film's effects: a cut settled with `effects.enabled` on keeps a dynamic plan,
and only such a cut gets the look. With effects off, on a render worker that draws none, and
for a cut made before there were plans, the film goes in and out of its cards as it always did.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from immich_memories.generate_film_effects import plan_of
from immich_memories.processing.render_worker_abilities import draws_effects
from immich_memories.processing.shot_faces import read_face_boxes
from immich_memories.processing.soft_look import BLUR, SoftLook

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblySettings

__all__ = ["with_soft_look"]

logger = logging.getLogger(__name__)


def with_soft_look(params: GenerationParams, settings: AssemblySettings) -> None:
    """Give the film's settings the look when its cut has one."""
    if not _has_a_plan(params):
        return
    # WHY the run's own assets and not the prepared clips: a photo's clip carries no faces.
    settings.soft_look = SoftLook(
        frozenset(
            clip.asset.id
            for clip in params.clips
            if not clip.asset.people and read_face_boxes(clip.asset, params.client) == []
        )
    )
    if settings.title_screens is not None and params.config.title_screens.fade_color == BLUR:
        settings.title_screens.fade_color = BLUR


def _has_a_plan(params: GenerationParams) -> bool:
    if not draws_effects(params.config):
        return False
    try:
        return plan_of(params) is not None
    except (OSError, ValueError):  # what reads its units says so
        logger.debug("The dynamic plan could not be read", exc_info=True)
        return False
