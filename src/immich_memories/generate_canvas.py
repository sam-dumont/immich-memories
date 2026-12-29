"""The one pixel canvas a render uses, resolved from its request and its cut."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from immich_memories.generate_shot_layout import film_look, voting_shots
from immich_memories.processing.output_canvas import (
    OutputCanvas,
    capped_for,
    hardware_hevc_available,
    resolve_output_canvas,
)
from immich_memories.processing.screen_fill import FilmLook

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams


def resolve_generation_canvas(params: GenerationParams) -> OutputCanvas:
    """Return and memoize the canvas for one generation request."""
    if params.output_canvas is None:
        shots, look = None, FilmLook()
        if params.output_orientation in {None, "auto"}:
            look = film_look(params)
            shots = voting_shots(params, look)
        params.output_canvas = resolve_output_canvas(
            resolution=params.output_resolution,
            orientation=params.output_orientation,
            configured_resolution=params.config.output.resolution_tuple,
            clips=params.clips,
            hardware_hevc=partial(hardware_hevc_available, params.config),
            shots=shots,
            look=look,
        )
    params.output_canvas = capped_for(params.config.tier, params.output_canvas)
    return params.output_canvas
