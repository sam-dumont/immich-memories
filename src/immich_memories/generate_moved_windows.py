"""The render's side of `analysis.dynamic.moved_windows`: two videos cut where somebody walks on.

It is done before the sources are prepared, so a video is cut once, at the window it plays. A
video whose length has changed since the plan was made keeps its own window, and the two shots
cut plainly.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.units import Unit
from immich_memories.processing.drawn_joins import CARRY_ON, join_frames_around
from immich_memories.processing.join_canvas import JOIN_RATE

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from immich_memories.generate import GenerationParams

__all__ = ["can_meet", "with_moved_windows"]

logger = logging.getLogger(__name__)

# Seconds two windows may differ by and be the same one.
_SAME = 0.02
Window = tuple[float, float]


def with_moved_windows(params: GenerationParams, units: Iterable[Unit]) -> GenerationParams:
    """The render with the videos of these joins at the moments they meet, each with the footage
    the join shows of it beyond its window."""
    segments, spares = params.clip_segments.copy(), params.clip_spares.copy()
    for unit in units:
        windows = _windows(unit)
        if windows is None or not can_meet(params, unit):
            continue
        before, after = join_frames_around(CARRY_ON, JOIN_RATE)
        first, second = windows
        segments |= windows
        spares[first] = (spares.get(first, (0.0, 0.0))[0], after / JOIN_RATE)
        spares[second] = (before / JOIN_RATE, spares.get(second, (0.0, 0.0))[1])
    return replace(params, clip_segments=segments, clip_spares=spares)


def can_meet(params: GenerationParams, unit: Unit) -> bool:
    """Whether the two videos of a join are as long as when it was made for them. What a Live Photo
    plays is certified, and stays."""
    windows = _windows(unit)
    live = {clip.asset.id for clip in params.clips if clip.editorial_live_manifest is not None}
    return (
        windows is not None
        and not live & set(windows)
        and all(_as_long(params.clip_segments.get(key), window) for key, window in windows.items())
    )


def _windows(unit: Unit) -> Mapping[str, Window] | None:
    """What each video of the join plays, in the film's order; None for a join without any."""
    if unit.effect != CARRY_ON:
        return None
    try:
        (start, end), (next_start, next_end) = unit.options["windows"]
        first, second = (picture.asset_id for picture in unit.pictures)
        return {
            first: (float(start), float(end)),
            second: (float(next_start), float(next_end)),
        }
    except (KeyError, TypeError, ValueError):  # WHY: read from a file, which may be damaged
        logger.debug("A join has no windows that can be read")
        return None


def _as_long(shown: Window | None, window: Window) -> bool:
    return shown is not None and abs((shown[1] - shown[0]) - (window[1] - window[0])) < _SAME
