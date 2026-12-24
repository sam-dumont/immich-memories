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

Where the song has a peak and the film a biggest moment (#3136), the join into that
moment goes on the peak's beat, if that is within 4 s of it. The photos before it take
or give the difference and the photos after it give it back, each at most a beat, along
a drift that grows towards the moment and closes by the end. A peak the film can't reach
changes nothing: there is no partial shift.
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
# The farthest the biggest moment is moved to meet the song's peak.
_PEAK_REACH_SECONDS = 4.0
# A photo keeps at least this much of itself outside its fades.
_PHOTO_OWN_SECONDS = 1.0


@dataclass(frozen=True)
class Shot:
    """A shot's length in frames, and how many frames it may gain or lose.

    ``hold`` is for stills alone: the frames one would hold longer in the song's quiet
    part, or pay for another to. None for every other shot, which the quiet part leaves be.
    """

    frames: int
    grow: int = 0
    shrink: int = 0
    hold: int | None = None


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
    """The join into the film's biggest moment, and the second of the song's peak."""

    join: int
    seconds: float


@dataclass(frozen=True)
class _Course:
    """The drift each join is chosen around, and a join held on one frame of the film."""

    drifts: list[int]
    held: tuple[int, float] | None = None
    # A second course the search also stays within reach of: the cut before the quiet part.
    also: list[int] | None = None


def beat_frames(
    shots: Sequence[Shot],
    transitions: Sequence[str],
    fade_frames: int,
    fps: float,
    beats: Sequence[float],
    period: float,
    bars: Sequence[float] = (),
    peak: Peak | None = None,
    quiet: tuple[float, float] | None = None,
) -> list[int]:
    """Each shot's length in frames, with as many joins on a beat as the shots can reach.

    Moving one join moves every join after it, and a video can't give back what an
    earlier move added, so joins aren't chosen one at a time: the pass weighs every
    drift the film can carry (at most a beat either way) and keeps the lengths that put
    the most joins on a beat, then the most of those on one of the ``bars``, then the
    joins closest to their beat, then the least moved.

    With a ``peak`` in reach, its join is held on the peak's beat and the drift widens
    towards it, closing to within a beat at the end; out of reach, the peak is ignored.

    With a ``quiet`` part (start, end, in seconds), the stills in it then hold longer on the
    beat and the other stills pay, unless that would cost the peak or a join on a beat.
    """
    return _fit(shots, transitions, fade_frames, fps, beats, period, bars, peak, quiet)[0]


def _fit(
    shots: Sequence[Shot],
    transitions: Sequence[str],
    fade_frames: int,
    fps: float,
    beats: Sequence[float],
    period: float,
    bars: Sequence[float],
    peak: Peak | None,
    quiet: tuple[float, float] | None,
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
    course = _Course([0] * len(joins))
    moves = None
    if peak is not None:
        towards = _to_the_peak(shots, joins, targets, peak, fps, budget)
        if isinstance(towards, str):
            refused = towards
        elif moves := _search(shots, joins, targets, bar_lines, budget, towards):
            course = towards
        else:
            refused = "the shots around it cannot move it there"
    moves = moves or _search(shots, joins, targets, bar_lines, budget, course) or []
    if quiet is not None and moves:
        part = (quiet[0] * fps, quiet[1] * fps)
        moves = _breathe(shots, moves, joins, targets, bar_lines, budget, course, part)
    for index, move in enumerate(moves):
        frames[index] += move
    return frames, refused


def _breathe(
    shots: Sequence[Shot],
    moves: list[int],
    joins: Sequence[float],
    targets: np.ndarray,
    bar_lines: np.ndarray,
    budget: int,
    course: _Course,
    quiet: tuple[float, float],
) -> list[int]:
    """``moves`` again, with the stills of the quiet part holding longer and the others paying.

    Shots that are no still keep their move, and none in the quiet part gets shorter. The moves come back as they were when nothing
    holds longer, or when holding would take a join off the beat.
    """
    inside = _playing_in(shots, joins, moves, quiet)
    wanted = [
        max(0, min(shot.hold, shot.grow - move)) if within and shot.hold else 0
        for shot, move, within in zip(shots, moves, inside, strict=False)
    ]
    changes = _paid_for(shots, moves, inside, wanted, course)
    if not any(changes):
        return moves
    pinned = [_pinned(*each) for each in zip(shots, moves, inside, strict=False)]
    drifts = [round(float(drift)) for drift in np.cumsum(np.add(moves, changes))]
    held = _Course(drifts, course.held, also=[int(drift) for drift in np.cumsum(moves)])
    longer = [(move, want) if want else None for move, want in zip(moves, wanted, strict=True)]
    again = _search(pinned, joins, targets, bar_lines, budget, held, longer)
    if again is None or _on_targets(joins, again, targets) < _on_targets(joins, moves, targets):
        return moves
    gained = sum(now - was for now, was, want in zip(again, moves, wanted, strict=True) if want)
    return again if gained > 0 else moves


def _pinned(shot: Shot, move: int, inside: bool) -> Shot:
    """What a shot may still do once the quiet part is read: a still outside it moves as it
    did, a still inside never gets shorter, any other shot keeps its move."""
    if shot.hold is None:
        return replace(shot, grow=move, shrink=-move)
    return replace(shot, shrink=-move) if inside else shot


def _playing_in(
    shots: Sequence[Shot],
    joins: Sequence[float],
    moves: Sequence[int],
    quiet: tuple[float, float],
) -> list[bool]:
    """Whether the middle of each shot that has an outgoing join plays in ``quiet``."""
    ends = [join + drift for join, drift in zip(joins, np.cumsum(moves), strict=True)]
    return [
        quiet[0] <= (start + end) / 2 < quiet[1]
        for start, end, _ in zip([0.0, *ends], ends, shots, strict=False)
    ]


def _paid_for(
    shots: Sequence[Shot],
    moves: Sequence[int],
    inside: Sequence[bool],
    wanted: Sequence[int],
    course: _Course,
) -> list[float]:
    """Each shot's change for the holds ``wanted``: longer inside, the other stills shorter.

    A held join stays where it is, so what holds before it is paid before it. The payment is
    shared out over every still that can give, and holds no more than they can give.
    """
    changes = [0.0] * len(moves)
    split = len(moves) if course.held is None else course.held[0] + 1
    for side in (range(split), range(split, len(moves))):
        spare = {
            i: shots[i].shrink + moves[i]
            for i in side
            if shots[i].hold is not None and not inside[i]
        }
        asked, given = sum(wanted[i] for i in side), sum(spare.values())
        if not asked or not given:
            continue
        paid = min(asked, given)
        for i in side:
            changes[i] = wanted[i] * paid / asked - spare.get(i, 0) * paid / given
    return changes


def _on_targets(joins: Sequence[float], moves: Sequence[int], targets: np.ndarray) -> int:
    """How many joins are within a frame of a beat once ``moves`` are made."""
    return sum(
        _off_the_beat(targets, join + drift) <= 1.0
        for join, drift in zip(joins, np.cumsum(moves), strict=True)
    )


def _to_the_peak(
    shots: Sequence[Shot],
    joins: Sequence[float],
    targets: np.ndarray,
    peak: Peak,
    fps: float,
    budget: int,
) -> _Course | str:
    """The course that carries the peak's join to the peak's beat, or why there is none.

    The drift it is chosen around grows with what the shots before can give, and falls
    with what the shots after can give back, so the change is spread over all of them.
    """
    wanted = peak.seconds * fps
    beat = float(targets[np.argmin(np.abs(targets - wanted))])
    if abs(beat - wanted) > budget:
        return "the song has no clear beat at its peak"
    shift = beat - joins[peak.join]
    if abs(shift) > _PEAK_REACH_SECONDS * fps:
        return f"the song's peak is {abs(shift) / fps:.1f} s from it"
    later = shift > 0
    before = [s.grow if later else s.shrink for s in shots[: peak.join + 1]]
    after = [s.shrink if later else s.grow for s in shots[peak.join + 1 : len(joins)]]
    if sum(before) < abs(shift) - 1:
        return "the shots before it cannot move it that far"
    if sum(after) < abs(shift) - budget:
        return "the shots after it cannot give the time back"
    rise = np.cumsum(before) / max(1, sum(before))
    fall = 1 - np.cumsum(after) / max(1, sum(after))
    drifts = [round(shift * float(share)) for share in (*rise, *fall)]
    return _Course(drifts, (peak.join, beat))


Score = tuple[int, int, int, float, float, int]


def _search(
    shots: Sequence[Shot],
    joins: Sequence[float],
    targets: np.ndarray,
    bar_lines: np.ndarray,
    budget: int,
    course: _Course,
    longer: Sequence[tuple[int, int] | None] = (),
) -> list[int] | None:
    """Each shot's move, for drifts within a beat of the course that end within a beat.

    ``longer`` gives, for a shot that would hold in the quiet part, its move without it and
    the most frames worth gaining on that.
    """
    # drift -> (joins on a beat, frames held longer in the quiet part, joins on a bar line,
    # -how far from the course, -their distance to the beat, -frames moved)
    best: dict[int, Score] = {0: (0, 0, 0, 0.0, 0.0, 0)}
    steps: list[dict[int, tuple[int, int]]] = []
    for index, join in enumerate(joins):
        centre = course.drifts[index]
        other = centre if course.also is None else course.also[index]
        misses = {
            after: _off_the_beat(targets, join + after)
            for after in range(min(centre, other) - budget, max(centre, other) + budget + 1)
        }
        if course.held and course.held[0] == index:
            frame = course.held[1]
            misses = {a: m for a, m in misses.items() if abs(join + a - frame) <= 1.0}
        barred = {after for after in misses if _off_the_beat(bar_lines, join + after) <= 1.0}
        # Only a film going to a peak is held to its course: any other keeps the frames it had.
        steered = bool(course.held or longer)
        strays = {a: ((a - centre) / budget) ** 2 if steered else 0.0 for a in misses}
        holds = longer[index] if longer else None
        best, step = _next_drifts(best, shots[index], misses, barred, strays, holds)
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
    holds: tuple[int, int] | None,
) -> tuple[dict[int, Score], dict[int, tuple[int, int]]]:
    """Every drift one more join can leave, its best score, and the move that gave it."""
    reached: dict[int, Score] = {}
    step: dict[int, tuple[int, int]] = {}
    for drift, (landed, held, on_bar, strayed, off, moved) in best.items():
        for move in range(-shot.shrink, shot.grow + 1):
            after = drift + move
            if after not in misses:
                continue
            on = misses[after] <= 1.0
            score = (
                landed + on,
                held + (0 if holds is None else min(move - holds[0], holds[1])),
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
    usual: int = 0,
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
        shrink = max(0, min(beat, length - _least(clip, fps)))
        longest = max(cell.duration for cell in clip.cells)
        return Shot(length, beat, shrink, _hold(int(longest * fps), usual, beat))
    if clip.is_photo:
        edges = sum(edge_frames(kind, fade_frames) for kind in sides)
        own = length - edges - round(_PHOTO_OWN_SECONDS * fps)
        return Shot(length, beat, max(0, min(beat, own)), _hold(length, usual, beat))
    return Shot(length, grow=_past_window(clip.tail_reach, fps))


def _hold(length: int, usual: int, beat: int) -> int:
    """Frames a still would hold longer in a quiet part: up to a beat over the film's usual.

    A still that already holds that long there asks for nothing.
    """
    return max(0, min(beat, usual + beat - length))


def _usual_hold(clips: Sequence[AssemblyClip], fps: int) -> int:
    """The frames the film's photographs usually hold: their median, 0 without one."""
    holds = [int(clip.duration * fps) for clip in clips if clip.is_photo and not clip.cells]
    return int(np.median(holds)) if holds else 0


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
    usual, beat = _usual_hold(clips, fps), round(period * fps)
    shots = [
        _shot(clip, (joins[i], joins[i + 1]), fps, fade_frames, beat, redrawn, usual)
        for i, clip in enumerate(clips)
    ]
    peak = _peak_of(clips, cues)
    drawn = [shot.frames for shot in shots]
    frames, refused = _fit(
        shots, transitions, fade_frames, fps, beats, period, cues.bars, peak, cues.quiet
    )
    if refused:
        logger.info("The biggest moment stays off the song's peak: %s", refused)
    elif peak is not None:
        without = beat_frames(
            shots, transitions, fade_frames, fps, beats, period, cues.bars, quiet=cues.quiet
        )
        laid = [join_frames(each, transitions, fade_frames) for each in (drawn, frames, without)]
        _log_peak(*laid, peak=peak, beats=beats, fps=fps)
    _log_moves(drawn, frames, transitions, fps, fade_frames, beats, cues)
    return [
        clip if now == shot.frames else replace(clip, duration=(now + 0.5) / fps)
        for clip, shot, now in zip(clips, shots, frames, strict=True)
    ]


def _peak_of(clips: Sequence[AssemblyClip], cues: SongCues) -> Peak | None:
    """The join into the biggest moment's shot, or the shared slot that holds it."""
    if cues.peak is None or cues.moment is None:
        return None
    for index, clip in enumerate(clips):
        if index and cues.moment in (clip.asset_id, *(cell.asset_id for cell in clip.cells)):
            return Peak(index - 1, cues.peak)
    logger.info("The biggest moment has no join to put on the song's peak")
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
    if cues.quiet:
        start, end = cues.quiet
        logger.info("The song is quiet from %s to %s", _clock(start), _clock(end))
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
