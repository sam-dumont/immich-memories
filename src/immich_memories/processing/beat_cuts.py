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

The biggest moment gets first pick of the song's peak (#3136). Chapters then try
to open on section starts, in film order. The shots between take or give the
difference, each at most a beat. A join more than 4 s away, or one the shots
can't reach, leaves the others as they were.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

import numpy as np

from immich_memories.processing.join_policy import CHAPTER_CARDS, CUT, edge_frames, overlap_frames
from immich_memories.processing.song_cues import SongCues
from immich_memories.processing.song_pace import paced_frames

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


class DrawnUnits(StillLengths, Protocol):
    """Draws the units of the film's dynamic plan again, and knows which it put in the film."""

    def not_shown(self, clips: Sequence[AssemblyClip]) -> int:
        """How many of its units none of ``clips`` plays the drawing of."""

    def get_ready(self, clips: Sequence[AssemblyClip]) -> None:
        """Get what the drawings of these clips need from elsewhere, for all of them at once."""
        ...


# How far a video's join may move: later only, into the footage past its window.
VIDEO_REACH_SECONDS = 0.15
# The farthest a join can move to meet the peak or a section start.
_PEAK_REACH_SECONDS = 4.0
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


@dataclass(frozen=True)
class Peak:
    """A join into the biggest moment or a chapter, and the second it aims for."""

    join: int
    seconds: float


@dataclass(frozen=True)
class _Course:
    """The drift each join is chosen around, and the frame of each held join."""

    drifts: list[int]
    held: dict[int, float]


def beat_frames(
    shots: Sequence[Shot],
    transitions: Sequence[str],
    fade_frames: int,
    fps: float,
    beats: Sequence[float],
    period: float,
    bars: Sequence[float] = (),
    peak: Peak | None = None,
) -> list[int]:
    """Each shot's length in frames, with as many joins on a beat as the shots can reach.

    Moving one join moves every join after it, and a video can't give back what an
    earlier move added, so joins aren't chosen one at a time: the pass weighs every
    drift the film can carry (at most a beat either way) and keeps the lengths that put
    the most joins on a beat, then the most of those on one of the ``bars``, then the
    joins closest to their beat, then the least moved.

    With a ``peak`` in reach, its join is held on the peak's beat and the drift widens
    towards it, closing to within a beat at the end; out of reach, the peak is ignored.
    """
    return _fit(shots, transitions, fade_frames, fps, beats, period, bars, peak)[0]


def _fit(
    shots: Sequence[Shot],
    transitions: Sequence[str],
    fade_frames: int,
    fps: float,
    beats: Sequence[float],
    period: float,
    bars: Sequence[float],
    peak: Peak | None,
    chapters: Sequence[Peak] = (),
) -> tuple[list[int], str | None]:
    """``beat_frames``, and why the peak was left alone when it was."""
    frames = [shot.frames for shot in shots]
    if not beats or period <= 0 or not transitions:
        return frames, None
    targets = np.array(sorted(beat * fps for beat in beats))
    bar_lines = np.array(sorted(bar * fps for bar in bars))
    budget = int(period * fps)
    joins = join_frames(frames, transitions, fade_frames)
    refused = None
    held: list[Peak] = []
    moves = None
    priorities = [peak, *chapters] if peak is not None else chapters
    for cue in priorities:
        trial = sorted([*held, cue], key=lambda p: p.join)
        course = _to_the_peak(shots, joins, targets, trial, fps, budget)
        if not isinstance(course, str):
            candidate = _search(shots, joins, targets, bar_lines, budget, course)
            if candidate is not None:
                held, moves = trial, candidate
                continue
            course = "the shots around it cannot move it there"
        if cue is peak:
            refused = course
        else:
            logger.info(
                "The chapter at %s misses its section start: %s",
                _clock(joins[cue.join] / fps),
                course,
            )
    if moves is None:
        moves = (
            _search(shots, joins, targets, bar_lines, budget, _Course([0] * len(joins), {})) or []
        )
    for index, move in enumerate(moves):
        frames[index] += move
    return frames, refused


def _to_the_peak(
    shots: Sequence[Shot],
    joins: Sequence[float],
    targets: np.ndarray,
    peaks: Sequence[Peak],
    fps: float,
    budget: int,
) -> _Course | str:
    """Share each change in drift among the shots since the last held join, in film order."""
    held: dict[int, float] = {}
    drifts: list[int] = []
    previous = 0.0
    for peak in peaks:
        wanted = peak.seconds * fps
        beat = float(targets[np.argmin(np.abs(targets - wanted))])
        if abs(beat - wanted) > budget:
            return "the song has no clear beat there"
        shift = beat - joins[peak.join]
        if abs(shift) > _PEAK_REACH_SECONDS * fps:
            return f"the beat is {abs(shift) / fps:.1f} s from it"
        if peak.join in held and held[peak.join] != beat:
            return "the join is already held on another beat"
        change = shift - previous
        room = _room(shots[len(drifts) : peak.join + 1], change)
        if sum(room) < abs(change) - 1:
            return "the shots before it cannot move it that far"
        shares = np.cumsum(room) / max(1, sum(room))
        drifts.extend(round(previous + change * float(share)) for share in shares)
        held[peak.join] = beat
        previous = shift
    after = _room(shots[len(drifts) : len(joins)], -previous)
    if sum(after) < abs(previous) - budget:
        return "the shots after it cannot give the time back"
    fall = 1 - np.cumsum(after) / max(1, sum(after))
    drifts.extend(round(previous * float(share)) for share in fall)
    return _Course(drifts, held)


def _room(shots: Sequence[Shot], change: float) -> list[int]:
    return [s.grow if change > 0 else s.shrink for s in shots]


Score = tuple[int, int, float, float, int]


def _search(
    shots: Sequence[Shot],
    joins: Sequence[float],
    targets: np.ndarray,
    bar_lines: np.ndarray,
    budget: int,
    course: _Course,
) -> list[int] | None:
    """Each shot's move, for drifts within a beat of the course that end within a beat."""
    # drift -> (joins on a beat, of them on a bar line, -how far from the course towards
    # a peak, -their distance to the beat, -frames moved)
    best: dict[int, Score] = {0: (0, 0, 0.0, 0.0, 0)}
    steps: list[dict[int, tuple[int, int]]] = []
    for index, join in enumerate(joins):
        centre = course.drifts[index]
        misses = {
            after: _off_the_beat(targets, join + after)
            for after in range(centre - budget, centre + budget + 1)
        }
        if index in course.held:
            frame = course.held[index]
            misses = {a: m for a, m in misses.items() if abs(join + a - frame) <= 1.0}
        barred = {after for after in misses if _off_the_beat(bar_lines, join + after) <= 1.0}
        # With nothing held, keep the same frames as a film without cues.
        strays = {a: ((a - centre) / budget) ** 2 if course.held else 0.0 for a in misses}
        best, step = _next_drifts(best, shots[index], misses, barred, strays)
        steps.append(step)
    ends = [drift for drift in best if abs(drift) <= budget]
    if not ends:
        return None
    drift = max(ends, key=lambda end: (best[end], -abs(end)))
    moves = []
    for step in reversed(steps):
        drift, move = step[drift]
        moves.append(move)
    return moves[::-1]


def _next_drifts(
    best: dict[int, Score],
    shot: Shot,
    misses: dict[int, float],
    barred: set[int],
    strays: dict[int, float],
) -> tuple[dict[int, Score], dict[int, tuple[int, int]]]:
    """Every drift one more join can leave, its best score, and the move that gave it."""
    reached: dict[int, Score] = {}
    step: dict[int, tuple[int, int]] = {}
    for drift, (landed, on_bar, strayed, off, moved) in best.items():
        for move in range(-shot.shrink, shot.grow + 1):
            after = drift + move
            if after not in misses:
                continue
            on = misses[after] <= 1.0
            score = (
                landed + on,
                on_bar + (on and after in barred),
                strayed - strays[after],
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
    drawn = clip.is_photo or clip.cells or clip.moments is not None
    if clip.is_title_screen or (drawn and not redrawn(clip)):
        return Shot(length)
    if clip.cells:
        past = [cell.tail_reach for cell in clip.cells if not cell.is_photo]
        if past:
            return Shot(length, grow=_past_window(min(past), fps))
        return Shot(length, grow=beat, shrink=max(0, min(beat, length - _least(clip, fps))))
    if clip.is_photo and clip.moments is not None:
        return Shot(length, grow=beat, shrink=max(0, min(beat, length - _least(clip, fps))))
    if clip.is_photo:
        edges = sum(edge_frames(kind, fade_frames) for kind in sides)
        own = length - edges - round(_PHOTO_OWN_SECONDS * fps)
        return Shot(length, grow=beat, shrink=max(0, min(beat, own)))
    return Shot(length, grow=_past_window(clip.tail_reach, fps))


def _least(slot: AssemblyClip, fps: int) -> int:
    """The fewest frames a slot of photos plays: its motion, and its longest photo's time."""
    if slot.moments is not None:
        return math.ceil(slot.moments.least_seconds * fps - 1e-6)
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
    beat = round(period * fps)

    def limits(sequence: Sequence[AssemblyClip]) -> list[Shot]:
        return [
            _shot(clip, (joins[i], joins[i + 1]), fps, fade_frames, beat, redrawn)
            for i, clip in enumerate(sequence)
        ]

    def at_lengths(lengths: list[int]) -> list[AssemblyClip]:
        return [
            clip if now == was else replace(clip, duration=(now + 0.5) / fps)
            for clip, was, now in zip(clips, drawn, lengths, strict=True)
        ]

    shots = limits(clips)
    peak = _peak_of(clips, cues)
    drawn = [shot.frames for shot in shots]
    if cues.quiet or cues.chorus:
        bounds = [0.0, *join_frames(drawn, joins[1:], fade_frames)]
        paced = paced_frames(clips, shots, bounds, fps, beat, cues)
        shots = limits(at_lengths(paced))
    frames, refused = _fit(
        shots, transitions, fade_frames, fps, beats, period, cues.bars, peak, _chapters(clips, cues)
    )
    if refused:
        logger.info("The biggest moment stays off the song's peak: %s", refused)
    elif peak is not None:
        without = beat_frames(shots, transitions, fade_frames, fps, beats, period, cues.bars)
        laid = [join_frames(each, transitions, fade_frames) for each in (drawn, frames, without)]
        _log_peak(*laid, peak=peak, beats=beats, fps=fps)
    _log_moves(drawn, frames, transitions, fps, fade_frames, beats, cues)
    return at_lengths(frames)


def _peak_of(clips: Sequence[AssemblyClip], cues: SongCues) -> Peak | None:
    """The join into the biggest moment's shot, or the shared slot that holds it."""
    if cues.peak is None or cues.moment is None:
        return None
    if (join := _join_of(clips, cues.moment)) is not None:
        return Peak(join, cues.peak)
    logger.info("The biggest moment has no join to put on the song's peak")
    return None


def _chapters(clips: Sequence[AssemblyClip], cues: SongCues) -> list[Peak]:
    chapters = []
    for asset_id, start in cues.chapters:
        join = _join_of(clips, asset_id, chapter=True)
        if join is None:
            logger.info("The chapter has no join to put on the section start at %s", _clock(start))
        else:
            chapters.append(Peak(join, start))
    return sorted(chapters, key=lambda p: p.join)


def _join_of(clips: Sequence[AssemblyClip], asset_id: str, *, chapter: bool = False) -> int | None:
    for join, clip in enumerate(clips[1:]):
        if asset_id not in (clip.asset_id, *(cell.asset_id for cell in clip.cells)):
            continue
        card = clips[join]
        if chapter and card.is_title_screen and card.asset_id.startswith(CHAPTER_CARDS):
            return join - 1 if join else None
        return join
    return None


def _log_peak(
    drawn: list[float],
    moved: list[float],
    without: list[float],
    *,
    peak: Peak,
    beats: Sequence[float],
    fps: int,
) -> None:
    logger.info(
        "The biggest moment lands on the song's peak at %s, moved %+.2f s; "
        "%d joins off the beat (%d without the peak)",
        _clock(moved[peak.join] / fps),
        (moved[peak.join] - drawn[peak.join]) / fps,
        len(moved) - _landed(moved, beats, fps),
        len(without) - _landed(without, beats, fps),
    )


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
