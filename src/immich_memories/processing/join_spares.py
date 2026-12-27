"""The picture two shots show on around a straight cut while a drawn join plays over it.

The film's own times don't move: a shot starts, ends and sounds where it did. Only its picture
runs on a little past the cut, under the join. A photo is drawn again long enough for it, so its
move goes on; a video has the footage around its window. What a file doesn't have is its first or
last picture, held.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from immich_memories.processing.drawn_joins import DRAWN_JOINS, DrawnJoin, join_frames_around
from immich_memories.processing.join_policy import CUT, edge_frames

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.beat_cuts import StillLengths

__all__ = [
    "LONGEST_LEAD_SECONDS",
    "LONGEST_TAIL_SECONDS",
    "Spare",
    "joins_on_cuts",
    "spare_frames",
    "with_spare_pictures",
]

logger = logging.getLogger(__name__)

# The most a join shows of a shot after its cut, and of a video before it.
LONGEST_TAIL_SECONDS = 1.0
LONGEST_LEAD_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class Spare:
    """Frames of a clip's picture shown before its start and after its end."""

    before: int = 0
    after: int = 0


def joins_on_cuts(
    clips: Sequence[AssemblyClip], transitions: Sequence[str], fps: float, fade_frames: int
) -> list[DrawnJoin | None]:
    """The drawn join of every place between two clips, None for one that stays as it is.

    A join needs a straight cut, the shot it was made for, and both shots long enough that it
    doesn't meet what happens at their other ends."""
    joins: list[DrawnJoin | None] = []
    busy = 0
    for index, kind in enumerate(transitions):
        clip, following = clips[index], clips[index + 1]
        join, taken = getattr(clip, "drawn_join", None), edge_frames(kind, fade_frames)
        if join is not None and (
            kind != CUT
            or join.effect not in DRAWN_JOINS
            or join.into != getattr(following, "asset_id", None)
        ):
            join = None
        if join is not None:
            before, after = join_frames_around(join.effect, fps)
            later = transitions[index + 1] if index + 1 < len(transitions) else CUT
            leaves = edge_frames(later, fade_frames)
            if busy + before <= int(clip.duration * fps) and after + leaves <= int(
                following.duration * fps
            ):
                taken = after
            else:
                logger.debug("A join has no room between its shots; they cut plainly")
                join = None
        joins.append(join)
        busy = taken
    return joins


def spare_frames(around: Sequence[tuple[int, int]]) -> list[Spare]:
    """What each clip shows beside its own frames, from the frames the join at each place between
    two of them takes before the cut and after it."""
    into, out_of = [(0, 0), *around], [*around, (0, 0)]
    return [Spare(a[0], b[1]) for a, b in zip(into, out_of, strict=True)]


def with_spare_pictures(
    clips: list[AssemblyClip],
    transitions: Sequence[str],
    fps: float,
    fade_frames: int,
    stills: StillLengths | None,
) -> list[AssemblyClip]:
    """The clips with the photos around a join drawn again, long enough to move under it."""
    if stills is None:
        return clips
    spares = spare_frames(
        [
            (0, 0) if join is None else join_frames_around(join.effect, fps)
            for join in joins_on_cuts(clips, transitions, fps, fade_frames)
        ]
    )
    # The ending plays the end of the last shot from its file as it is now.
    last = max((n for n, clip in enumerate(clips) if not clip.is_title_screen), default=0)
    return [
        clip if spare == Spare() or index == last else _longer(clip, spare, fps, stills)
        for index, (clip, spare) in enumerate(zip(clips, spares, strict=True))
    ]


def _longer(clip: AssemblyClip, spare: Spare, fps: float, stills: StillLengths) -> AssemblyClip:
    # A title that turns into the first photo already played its start.
    if not clip.is_photo or clip.input_seek > 0 or not stills.can(clip):
        return clip
    head, tail = spare.before / fps, spare.after / fps
    drawn = stills(replace(clip, duration=clip.duration + head + tail))
    if drawn is None:
        return clip
    return replace(
        clip,
        path=drawn.path,
        gain_map_hdr=drawn.gain_map_hdr,
        rotation_override=drawn.rotation_override,
        input_seek=head,
        head_reach=head,
        tail_reach=tail,
    )
