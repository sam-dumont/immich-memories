"""Move each join onto the music's beat, within what each shot allows (#2473).

The music is made before the film is drawn, so its beats are known when the
sequence is laid out. Each join can move as far as its outgoing shot allows: a
photo by up to a beat either way, when the run can draw it again at its new
length so its move stays whole; a shared slot of photos (#2468) the same, drawn
again whole, and in place for no less than its longest photo's own time;
a video only later and by at most 150 ms, into
the footage just past its selected window (it never loses a selected frame), and so does a slot that holds
one. A card, a title or a Live Photo's certified interval doesn't move. A fade's join is
the middle of its overlap, so the dissolve is centred on the beat. The pass only
moves time: the kind of every join stays as the join policy chose it.

Moving a join moves every join after it, so the film's length drifts. The pass
keeps that drift within one beat and picks the lengths for the whole film at
once, so the most joins land on a beat; a film without a beat is left as it is.
Where the song has confirmed bar lines (#3136), lengths that land as many joins on a
beat prefer those that land more of them on a bar line.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

import numpy as np

from immich_memories.processing.join_policy import CUT, edge_frames, overlap_frames
from immich_memories.processing.song_cues import SongCues

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip

logger = logging.getLogger(__name__)


class StillLengths(Protocol):
    """Draws a still, or a whole shared slot, again at a new length, so its move runs whole
    and never holds a frame."""

    def can(self, clip: AssemblyClip) -> bool:
        """Whether this still or slot can be drawn again."""
        ...

    def __call__(self, clip: AssemblyClip) -> AssemblyClip | None:
        """The still drawn at ``clip.duration``, or None when it can't be."""
        ...


# How far a video's join may move: later only, into the footage past its window.
VIDEO_REACH_SECONDS = 0.15
# A photo keeps at least this much of itself outside its fades.
_PHOTO_OWN_SECONDS = 1.0


@dataclass(frozen=True)
class Shot:
    """A shot's length in frames, and how many frames it may gain or lose."""

    frames: int
    grow: int = 0
    shrink: int = 0


def join_frames(frames: Sequence[int], transitions: Sequence[str], fade_frames: int) -> list[float]:
    """Frame of each join in the film: its cut, or the middle of its overlap."""
    joins, start = [], 0
    for length, kind in zip(frames, transitions, strict=False):
        overlap = overlap_frames(kind, fade_frames)
        joins.append(start + length - overlap / 2)
        start += length - overlap
    return joins


def beat_frames(
    shots: Sequence[Shot],
    transitions: Sequence[str],
    fade_frames: int,
    fps: float,
    beats: Sequence[float],
    period: float,
    bars: Sequence[float] = (),
) -> list[int]:
    """Each shot's length in frames, with as many joins on a beat as the shots can reach.

    Moving one join moves every join after it, and a video can't give back what an
    earlier move added, so joins aren't chosen one at a time: the pass weighs every
    drift the film can carry (at most a beat either way) and keeps the lengths that put
    the most joins on a beat, then the most of those on one of the ``bars``, then the
    joins closest to their beat, then the least moved.
    """
    frames = [shot.frames for shot in shots]
    if not beats or period <= 0 or not transitions:
        return frames
    targets = np.array(sorted(beat * fps for beat in beats))
    bar_lines = np.array(sorted(bar * fps for bar in bars))
    budget = int(period * fps)
    # drift -> (joins on a beat, of them on a bar line, -their distance to it, -frames moved)
    best: dict[int, Score] = {0: (0, 0, 0.0, 0)}
    steps: list[dict[int, tuple[int, int]]] = []
    for index, join in enumerate(join_frames(frames, transitions, fade_frames)):
        misses = {
            after: _off_the_beat(targets, join + after) for after in range(-budget, budget + 1)
        }
        barred = {after for after in misses if _off_the_beat(bar_lines, join + after) <= 1.0}
        best, step = _next_drifts(best, shots[index], misses, barred, budget)
        steps.append(step)
    drift = max(best, key=lambda end: (best[end], -abs(end)))
    for index in reversed(range(len(steps))):
        drift, move = steps[index][drift]
        frames[index] += move
    return frames


Score = tuple[int, int, float, int]


def _next_drifts(
    best: dict[int, Score], shot: Shot, misses: dict[int, float], barred: set[int], budget: int
) -> tuple[dict[int, Score], dict[int, tuple[int, int]]]:
    """Every drift one more join can leave, its best score, and the move that gave it."""
    reached: dict[int, Score] = {}
    step: dict[int, tuple[int, int]] = {}
    for drift, (landed, on_bar, off, moved) in best.items():
        for move in range(-shot.shrink, shot.grow + 1):
            after = drift + move
            if abs(after) > budget:
                continue
            on = misses[after] <= 1.0
            score = (
                landed + on,
                on_bar + (on and after in barred),
                off - (misses[after] if on else 0.0),
                moved - abs(move),
            )
            if after not in reached or score > reached[after]:
                reached[after] = score
                step[after] = (drift, move)
    return reached, step


def _off_the_beat(targets: np.ndarray, frame: float) -> float:
    """How many frames ``frame`` is from its nearest beat."""
    at = int(np.searchsorted(targets, frame))
    near = targets[max(0, at - 1) : at + 1]
    return float(np.min(np.abs(near - frame))) if near.size else float("inf")


def _shot(
    clip: AssemblyClip,
    sides: tuple[str, str],
    fps: int,
    fade_frames: int,
    beat: int,
    redrawn: Callable[[AssemblyClip], bool],
) -> Shot:
    """How far a clip may move its outgoing join: a card not at all, a photo a beat, a video 150 ms.

    A shared slot (#2468) of photos moves as a photo does, as long as its cells stay in place
    for its longest photo's own time. One that holds a video only grows, by what every video
    in it has past its window.
    """
    length = int(clip.duration * fps)
    if clip.is_title_screen or ((clip.is_photo or clip.cells) and not redrawn(clip)):
        return Shot(length)
    if clip.cells:
        past = [cell.tail_reach for cell in clip.cells if not cell.is_photo]
        if past:
            return Shot(length, grow=_past_window(min(past), fps))
        return Shot(length, grow=beat, shrink=max(0, min(beat, length - _least(clip, fps))))
    if clip.is_photo:
        edges = sum(edge_frames(kind, fade_frames) for kind in sides)
        own = length - edges - round(_PHOTO_OWN_SECONDS * fps)
        return Shot(length, grow=beat, shrink=max(0, min(beat, own)))
    return Shot(length, grow=_past_window(clip.tail_reach, fps))


def _least(slot: AssemblyClip, fps: int) -> int:
    """The fewest frames a slot of photos plays: its motion, and its longest photo's time."""
    if slot.slot_timing is None:
        return int(slot.duration * fps)
    held = max(cell.duration for cell in slot.cells)
    return math.ceil((sum(slot.slot_timing.regions) + held) * fps - 1e-6)


def _past_window(tail_reach: float, fps: int) -> int:
    """Frames a video may run past its selected window."""
    return int(min(tail_reach, VIDEO_REACH_SECONDS) * fps + 1e-6)


def on_the_beat(
    clips: Sequence[AssemblyClip],
    transitions: Sequence[str],
    fps: int,
    fade_frames: int,
    beats: Sequence[float],
    period: float,
    redrawn: Callable[[AssemblyClip], bool] = lambda _clip: True,
    cues: SongCues = SongCues(),
) -> list[AssemblyClip]:
    """The film's clips with each join moved onto a beat it can reach, the rest untouched.

    ``redrawn`` says which stills and shared slots can be drawn again at a new length; the others keep theirs.
    """
    if not beats or period <= 0:
        return list(clips)
    joins = [CUT, *transitions, CUT]
    shots = [
        _shot(clip, (joins[i], joins[i + 1]), fps, fade_frames, round(period * fps), redrawn)
        for i, clip in enumerate(clips)
    ]
    frames = beat_frames(shots, transitions, fade_frames, fps, beats, period, cues.bars)
    _log_moves([shot.frames for shot in shots], frames, transitions, fps, fade_frames, beats, cues)
    return [
        clip if now == shot.frames else replace(clip, duration=(now + 0.5) / fps)
        for clip, shot, now in zip(clips, shots, frames, strict=True)
    ]


def _log_moves(
    was: Sequence[int],
    frames: Sequence[int],
    transitions: Sequence[str],
    fps: int,
    fade_frames: int,
    beats: Sequence[float],
    cues: SongCues,
) -> None:
    before = join_frames(was, transitions, fade_frames)
    after = join_frames(frames, transitions, fade_frames)
    logger.info(
        "Cuts on the beat: %d of %d joins on a beat, %d moved; the film runs %+.2f s",
        _landed(after, beats, fps),
        len(transitions),
        sum(1 for old, now in zip(was, frames, strict=True) if now != old),
        (sum(frames) - sum(was)) / fps,
    )
    if cues.bars:
        on_bar = _landed(after, cues.bars, fps)
        logger.info("Cuts on a bar line: %d of %d joins", on_bar, len(transitions))
    logger.info(
        "Joins moved onto the beat: %s",
        ", ".join(
            f"{_clock(old / fps)} to {_clock(new / fps)}"
            for old, new in zip(before, after, strict=True)
            if old != new
        ),
    )


def _landed(joins: Sequence[float], times: Sequence[float], fps: int) -> int:
    """How many joins fall within a frame of one of ``times``."""
    frames = np.array(sorted(time * fps for time in times))
    return sum(1 for join in joins if _off_the_beat(frames, join) <= 1)


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:05.2f}"
