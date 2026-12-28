"""The joins that use a part of a picture, told where the film shows that picture.

Done once the film's clips are final: a photo drawn again at another length moves otherwise.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.processing.drawn_joins import CROSSING, PLACED_JOINS, DrawnJoin
from immich_memories.processing.join_canvas import JOIN_RATE
from immich_memories.processing.join_views import FittedPicture, PicturePlace, ShotView

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["with_places"]

logger = logging.getLogger(__name__)

# A clip's picture, upright: width over height, or None when nobody can say.
AspectOf = Callable[["AssemblyClip"], float | None]


def with_places(
    clips: Sequence[AssemblyClip], frame: float, fps: float, aspect_of: AspectOf
) -> list[AssemblyClip]:
    """The clips with those joins ready to draw. One that can't be is taken off, and says so."""
    placed = list(clips)
    for index, clip in enumerate(placed):
        join = clip.drawn_join
        if join is None or join.effect not in PLACED_JOINS:
            continue
        following = placed[index + 1] if index + 1 < len(placed) else None
        try:
            ready = (
                None if following is None else _placed(join, clip, following, frame, fps, aspect_of)
            )
        except (IndexError, KeyError, TypeError, ValueError):  # WHY: a plan may be damaged
            ready = None
        if ready is None:
            logger.info(
                "Two shots cut plainly: the film doesn't show what joins them (%s)", join.effect
            )
        placed[index] = replace(clip, drawn_join=ready)
    return placed


def _placed(
    join: DrawnJoin,
    clip: AssemblyClip,
    following: AssemblyClip,
    frame: float,
    fps: float,
    aspect_of: AspectOf,
) -> DrawnJoin | None:
    if not (_still_there(clip) if join.effect == CROSSING else clip.is_photo):
        return None
    first, second = (_place(shot, frame, aspect_of) for shot in (clip, following))
    if first is None or second is None:
        return None
    ends = clip.input_seek + int(clip.duration * fps) / fps
    places = ShotView(first, ends), ShotView(second, following.input_seek)
    return replace(join, options={**join.options, "places": places})


def _still_there(clip: AssemblyClip) -> bool:
    """What crosses the lens goes on past the cut: held on its last picture, it would stop."""
    track = clip.drawn_join.options.get("track") if clip.drawn_join else None
    if clip.is_photo or not track:
        return False
    return clip.tail_reach >= max(float(row[0]) for row in track) / JOIN_RATE


def _place(clip: AssemblyClip, frame: float, aspect_of: AspectOf) -> PicturePlace | None:
    if clip.is_photo or clip.cells or clip.moments is not None:
        return clip.place
    aspect = aspect_of(clip)
    return None if aspect is None else FittedPicture(aspect, frame)
