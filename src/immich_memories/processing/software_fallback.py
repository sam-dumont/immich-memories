"""One way back to software for every clip the app draws itself.

Photos, groups of photos, cards, maps and endings are encoded on their own and decoded again by the
film. When the hardware encoder fails on one of them, it is encoded once more in software.
"""

from __future__ import annotations

import inspect
import logging
import subprocess
from collections.abc import Callable
from functools import wraps
from typing import ParamSpec, TypeVar

from immich_memories.processing.encoding_plan import (
    EncodingPlan,
    intermediate_encoding_plan,
    software_fallback_plan,
    uses_hardware_encoder,
)
from immich_memories.processing.ffmpeg_runner import ffmpeg_error_excerpt
from immich_memories.processing.hardware_encode import EncodeFailed
from immich_memories.processing.preparation_fallbacks import note_fallback

logger = logging.getLogger(__name__)

_Made = TypeVar("_Made")
_Asked = ParamSpec("_Asked")


def encoding_in_software_on_failure(
    plan: EncodingPlan, encode: Callable[[EncodingPlan], _Made]
) -> _Made:
    """Encode with the plan, and once more in software when its hardware encoder fails.

    `encode` draws its frames again on the second call: the first has used them up.
    """
    try:
        return encode(plan)
    except (EncodeFailed, BrokenPipeError, subprocess.TimeoutExpired) as error:
        # A pipe breaks when FFmpeg stops halfway, with frames still to come.
        if not uses_hardware_encoder(plan):
            raise
        logger.warning(
            "Hardware encoder %s failed; encoding this clip in software: %s",
            plan.encoder,
            ffmpeg_error_excerpt(str(error), max_lines=3),
        )
    note_fallback("clip encoded in software: the hardware encoder failed")
    return encode(intermediate_encoding_plan(software_fallback_plan(plan)))


def falls_back_to_software(draw: Callable[_Asked, _Made]) -> Callable[_Asked, _Made]:
    """A function that draws and encodes a clip with its `encoding_plan`, run again from its start
    in software when the plan's hardware encoder fails."""
    signature = inspect.signature(draw)

    @wraps(draw)
    def with_a_way_back(*args: _Asked.args, **kwargs: _Asked.kwargs) -> _Made:
        asked = signature.bind(*args, **kwargs)
        plan = asked.arguments.get("encoding_plan")
        if plan is None:
            return draw(*args, **kwargs)

        def encode(used: EncodingPlan) -> _Made:
            asked.arguments["encoding_plan"] = used
            return draw(*asked.args, **asked.kwargs)

        return encoding_in_software_on_failure(plan, encode)

    return with_a_way_back
