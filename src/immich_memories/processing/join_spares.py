"""The picture two shots show on around a straight cut while a drawn join plays over it.

The film's own times don't move: a shot starts, ends and sounds where it did. Only its picture
runs on a little past the cut, under the join. A photo is drawn again long enough for it, so its
move goes on; a video has the footage around its window. What a file doesn't have is its first or
last picture, held.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from immich_memories.ending_timing import BORROWED_SECONDS, ENDING_SECONDS
from immich_memories.processing.card_joins import seen_behind
from immich_memories.processing.drawn_joins import (
    CARD_JOINS,
    INTO_CARD,
    OUT_OF_CARD,
    PLAYED_JOINS,
    DrawnJoin,
    join_frames_around,
)
from immich_memories.processing.join_policy import CUT, DIP, edge_frames

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.beat_cuts import StillLengths

__all__ = [
    "LONGEST_LEAD_SECONDS",
    "LONGEST_TAIL_SECONDS",
    "Spare",
    "joins_on_cuts",
    "spare_frames",
    "with_photos_moving",
    "with_spare_pictures",
]

logger = logging.getLogger(__name__)

# The most a film shows of a shot after its end (under the ending, a little less behind a card of
# two seconds), and of a video before its start (behind that card). A title shows its first shot
# for longer: a video stands on its earliest picture until then.
LONGEST_TAIL_SECONDS = ENDING_SECONDS - BORROWED_SECONDS
LONGEST_LEAD_SECONDS = 1.4


# What each join may stand on. A cut and a dip both leave the film's length alone.
_STANDS_ON = dict.fromkeys(PLAYED_JOINS, (CUT,)) | dict.fromkeys(CARD_JOINS, (CUT, DIP))


@dataclass(frozen=True, slots=True)
class Spare:
    """Frames of a clip's picture shown before its start and after its end."""

    before: int = 0
    after: int = 0


def _join_between(clip: AssemblyClip, following: AssemblyClip) -> DrawnJoin | None:
    """The join these two clips were given, None when it was made for another shot."""
    # A route map knows where the shot before it lands, whatever length the beat gave it.
    join = getattr(following, "entered_by", None) or getattr(clip, "drawn_join", None)
    if join is None or join.effect not in PLAYED_JOINS:
        return None
    return join if join.into == getattr(following, "asset_id", None) else None


def joins_on_cuts(
    clips: Sequence[AssemblyClip], transitions: Sequence[str], fps: float, fade_frames: int
) -> list[DrawnJoin | None]:
    """The drawn join of every place between two clips, None for one that stays as it is.

    A join needs a straight cut (a card's takes the place of a dip too), the shot it was made for,
    and both shots long enough that it doesn't meet what happens at their other ends."""
    joins: list[DrawnJoin | None] = []
    busy = 0
    for index, kind in enumerate(transitions):
        clip, following = clips[index], clips[index + 1]
        join, taken = _join_between(clip, following), edge_frames(kind, fade_frames)
        if join is not None and kind not in _STANDS_ON[join.effect]:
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
                logger.info("A join has no room between its shots; they cut plainly")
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
    # The ending already plays the end of the last shot from its file, so that file stays.
    last = max((n for n, clip in enumerate(clips) if not clip.is_title_screen), default=0)
    kept = last if last < len(clips) - 1 else None
    return [
        clip if index == kept else _longer(clip, spare, fps, stills)
        for index, (clip, spare) in enumerate(zip(clips, spares, strict=True))
    ]


def with_photos_moving(
    clips: list[AssemblyClip],
    fps: float,
    stills: StillLengths | None,
    *,
    behind: Mapping[int, float] | None = None,
    opening: float = 0.0,
    plays_on: float = 0.0,
    screens: StillLengths | None = None,
) -> list[AssemblyClip]:
    """The film's shots with each photo drawn once, as long as anything shows of it.

    `screens` draws the photos that share one, all of them together.

    `behind` holds the seconds of each card that lies over the shots beside it, by its place.
    `opening` is how many seconds before its start the title shows the first shot, and `plays_on`
    how many past its end the ending shows of the last one.

    WHY once: a photo's move is planned over the length it is drawn for. The title, the cards and
    the ending are made from its file before the film is put together, so a second drawing for the
    joins would move at another speed than the blur they show of the first."""
    if stills is None:
        return clips
    spares = _shown_beside(clips, fps, behind or {}, opening, plays_on)
    return [
        _drawn_on(clip, spares[index], fps, stills, screens) if index in spares else clip
        for index, clip in enumerate(clips)
    ]


def _shown_beside(
    clips: Sequence[AssemblyClip],
    fps: float,
    behind: Mapping[int, float],
    opening: float,
    plays_on: float,
) -> dict[int, Spare]:
    """What shows of each shot beside its own frames: under a join, a card, the title, the ending."""
    shots = [index for index, clip in enumerate(clips) if not clip.is_title_screen]
    spares = {index: Spare() for index in shots}

    def also(index: int, before: int = 0, after: int = 0) -> None:
        if index in spares:
            was = spares[index]
            spares[index] = Spare(max(was.before, before), max(was.after, after))

    for index, clip in enumerate(clips[:-1]):
        join = _join_between(clip, clips[index + 1])
        if join is not None:
            before, after = join_frames_around(join.effect, fps)
            also(index, after=after)
            also(index + 1, before=before)
    for index, seconds in behind.items():
        leaving, coming = seen_behind(seconds, fps)
        also(index - 1, after=max(leaving, join_frames_around(INTO_CARD, fps)[1]))
        also(index + 1, before=max(coming, join_frames_around(OUT_OF_CARD, fps)[0]))
    if shots:
        also(shots[0], before=math.ceil(opening * fps - 1e-6))
        also(shots[-1], after=math.ceil(plays_on * fps - 1e-6))
    return spares


def _drawn_on(
    clip: AssemblyClip,
    spare: Spare,
    fps: float,
    stills: StillLengths,
    screens: StillLengths | None,
) -> AssemblyClip:
    if not clip.cells:
        return _longer(clip, spare, fps, stills)
    # Photos that still come in and go out have their ways planned from their screen's edges.
    whole = clip.slot_timing is not None and clip.slot_timing.there
    return _longer(clip, spare, fps, screens) if screens is not None and whole else clip


def _longer(clip: AssemblyClip, spare: Spare, fps: float, stills: StillLengths) -> AssemblyClip:
    # A title that turned into the first photo has played its start, unless that start is still
    # to be shown under the join out of it.
    if not clip.is_photo or clip.input_seek > clip.head_reach or not stills.can(clip):
        return clip
    # Past that it is held: by then the shot is a small print on a map, or gone.
    spare = replace(spare, after=min(spare.after, int(LONGEST_TAIL_SECONDS * fps)))
    has = Spare(int(clip.head_reach * fps + 1e-6), int(clip.tail_reach * fps + 1e-6))
    if spare.before <= has.before and spare.after <= has.after:
        return clip
    head, tail = max(clip.input_seek, spare.before / fps), spare.after / fps
    drawn = stills(replace(clip, duration=clip.duration + head + tail))
    if drawn is None:
        return clip
    return replace(
        clip,
        path=drawn.path,
        gain_map_hdr=drawn.gain_map_hdr,
        rotation_override=drawn.rotation_override,
        place=drawn.place,
        input_seek=head,
        head_reach=head,
        tail_reach=tail,
    )
