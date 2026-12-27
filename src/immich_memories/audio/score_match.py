"""Where a song plays the notes its score writes.

Flash's audio opens partway into the score's first bar (measured from 0 to 3.5 quarter notes
in), so neither the file's start nor the drums say which beat opens the score's bar 1. The
melody does: each written note's pitch class is looked for among the onsets of the audio, at
every place the song could open. It also shows where Flash played a bar more or less than it
wrote, since the later notes then sit a whole bar away.

A melody that repeats within the bar leaves two places close; the chord symbols then say which.
The kick drum is a second opinion on the bar line, and can disagree with everything written.

Numpy only. Times come from the caller, on the song's measured beats.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from immich_memories.audio.abc_score import Score
from immich_memories.audio.audio_hops import HOP, RATE

# Long enough to tell two semitones apart from about 130 Hz up.
_WINDOW = 4096
_LOW_HZ, _HIGH_HZ = 130.0, 2100.0
# A rise is read over this many hops, and may be heard this many hops around its note.
_RISE_HOPS = 4
_AROUND = (-2, -1, 0, 1, 2)
# Offsets are tried this far apart, in quarter notes.
_STEP = 0.05
# A match further than this from the best one is another answer, not the same one.
_APART = 0.6
# The bars whose notes say where the song opens, one stretch of the agreement check, and the
# bars at each section's start that say where it fell.
_OPENING_BARS, _STRETCH_BARS, _SECTION_BARS = 16, 4, 8
# A section may have slipped this many bars either way.
_SLIP_BARS = 3
# How far a stretch may sit from a whole number of bars and still agree, in quarter notes.
_SAME_PLACE = 0.15
# Real songs with their own score measured 1.31 and up on the first and 0.92 and up on the
# second; with another song's score at most 1.31 and 0.45, apart from one 0.82 at 1.10.
STANDS_OUT = 1.2
AGREES = 0.7
_FEW_NOTES, _SECTION_NOTES = 8, 6
# A section heard much fainter than the opening is not heard.
_FAINT = 0.5
# Places whose notes match this share of the best one are still in the running for the chords,
# which must then favour the best one this much over each of them.
_CLOSE = 0.85
_CHORDS_STAND_OUT = 1.1
# The band a kick drum's fundamental falls in, in Hz.
_KICK_LOW_HZ, _KICK_HIGH_HZ = 30.0, 120.0
# How many times harder the kick must come in on one set of beats to overrule another.
_KICK_PREFERS = 2.0
# Chords are read this many samples apart.
_CHORD_HOP = 4 * HOP


@dataclass(frozen=True)
class Match:
    """``opens_on`` is the score's quarter at the start of the audio.

    ``stands_out`` is that place's match against the next best, ``agrees`` the share of
    4-bar stretches that sit a whole number of bars from it, and ``slips`` for each section the
    bars it came late (negative: early), or None when its notes don't settle it.
    ``bar_stands_out`` is ``stands_out`` with the places whole bars away left out: how sure the
    place in the bar is, whichever bar it is. ``chords_agree`` says the chords pick the same place among the close ones.
    """

    opens_on: float
    stands_out: float
    bar_stands_out: float
    agrees: float
    slips: tuple[int | None, ...]
    chords_agree: bool


def _levels(mono: np.ndarray, window: int, hop: int, low: float, high: float) -> np.ndarray:
    """Per hop, the magnitude of each frequency from ``low`` up to ``high``."""
    freqs = np.fft.rfftfreq(window, 1 / RATE)
    heard = (freqs >= low) & (freqs < high)
    half = np.zeros(window // 2, dtype=np.float32)
    padded = np.concatenate([half, mono.astype(np.float32), half])
    frames = np.lib.stride_tricks.sliding_window_view(padded, window)[::hop]
    taper = np.hanning(window).astype(np.float32)
    return np.concatenate(
        [
            np.abs(np.fft.rfft(frames[at : at + 256] * taper, axis=1))[:, heard]
            for at in range(0, len(frames), 256)
        ]
    )


def _by_class(mono: np.ndarray, window: int, hop: int, low: float, high: float) -> np.ndarray:
    """Per hop, the magnitude in each of the twelve pitch classes."""
    freqs = np.fft.rfftfreq(window, 1 / RATE)
    heard = freqs[(freqs >= low) & (freqs < high)]
    classes = np.round(12 * np.log2(heard / 261.626)).astype(int) % 12
    return _levels(mono, window, hop, low, high) @ np.eye(12, dtype=np.float32)[classes]


def _rises(mono: np.ndarray) -> np.ndarray:
    """Per hop and pitch class, how much louder that class got."""
    level = _by_class(mono, _WINDOW, HOP, _LOW_HZ, _HIGH_HZ)
    level = np.log1p(level)
    before = np.concatenate([np.repeat(level[:1], _RISE_HOPS, axis=0), level[:-_RISE_HOPS]])
    rise = np.maximum(level - before, 0)
    # A drum hit rises in every class at once.
    return np.maximum(rise - rise.mean(axis=1, keepdims=True), 0)


class _Ear:
    def __init__(
        self, mono: np.ndarray, score: Score, seconds_of: Callable[[np.ndarray], np.ndarray]
    ):
        self.rises = _rises(mono)
        self.seconds_of = seconds_of
        self.quarters = np.array([at for at, _ in score.notes])
        self.classes = np.array([pitch for _, pitch in score.notes])
        count, unit = score.metres[0]
        self.bar = count * 4 / unit

    def bars(self, first: int, end: int) -> np.ndarray:
        return (self.quarters >= first * self.bar) & (self.quarters < end * self.bar)

    def heard(self, notes: np.ndarray, opens_on: np.ndarray) -> np.ndarray:
        """For each place the song could open, the mean rise where ``notes`` would sound."""
        at = self.seconds_of(self.quarters[notes][None, :] - opens_on[:, None])
        hops = np.round(at * RATE / HOP).astype(int)
        inside = (hops >= -_AROUND[0]) & (hops < len(self.rises) - _AROUND[-1])
        hops = np.clip(hops, -_AROUND[0], len(self.rises) - 1 - _AROUND[-1])
        classes = self.classes[notes][None, :]
        rise = np.max([self.rises[hops + each, classes] for each in _AROUND], axis=0)
        counted = inside.sum(axis=1)
        mean = (rise * inside).sum(axis=1) / np.maximum(counted, 1)
        return np.where(counted >= _SECTION_NOTES, mean, 0.0)


def _best(places: np.ndarray, level: np.ndarray, apart: float) -> tuple[float, float, float]:
    """(place, its match, how far it stands above the next best one)."""
    top = int(level.argmax())
    others = level[np.abs(places - places[top]) > apart]
    second = float(others.max()) if others.size else 0.0
    return float(places[top]), float(level[top]), float(level[top]) / max(second, 1e-9)


def _agreement(ear: _Ear, opens_on: float) -> float:
    """The share of stretches that sit a whole number of bars from the opening."""
    slip = _SLIP_BARS * ear.bar + ear.bar / 2
    places = opens_on + np.arange(-slip, slip, _STEP)
    agreed = []
    last = int(ear.quarters.max() // ear.bar)
    for first in range(0, last + 1, _STRETCH_BARS):
        notes = ear.bars(first, first + _STRETCH_BARS)
        if notes.sum() < _FEW_NOTES:
            continue
        level = ear.heard(notes, places)
        if level.max() <= 0:
            continue
        off = (float(places[level.argmax()]) - opens_on + ear.bar / 2) % ear.bar - ear.bar / 2
        agreed.append(abs(off) <= _SAME_PLACE)
    return sum(agreed) / len(agreed) if agreed else 0.0


def _slip(ear: _Ear, notes: np.ndarray, opens_on: float, usual: float) -> int | None:
    """How many bars late ``notes`` sound, or None when no one place stands out."""
    if notes.sum() < _SECTION_NOTES:
        return None
    slips = np.arange(-_SLIP_BARS, _SLIP_BARS + 1)
    # Playing a bar late is opening a bar earlier in the score.
    places = opens_on - slips * ear.bar
    place, level, stands_out = _best(places, ear.heard(notes, places), ear.bar / 2)
    if stands_out < STANDS_OUT or level < _FAINT * usual:
        return None
    return int(round((opens_on - place) / ear.bar))


def _shape(classes: tuple[int, ...]) -> np.ndarray:
    """A chord as a unit vector over pitch classes, its own above zero."""
    shape = np.full(12, -len(classes) / 12)
    shape[list(classes)] += 1
    return shape / np.linalg.norm(shape)


class _Harmony:
    """What the song sounds against the score's opening chords, whole and bass note."""

    def __init__(self, ear: _Ear, mono: np.ndarray, score: Score):
        self.seconds_of = ear.seconds_of
        self.heard = [
            self._unit(_by_class(mono, window, _CHORD_HOP, low, high))
            for window, low, high in ((8192, _LOW_HZ, _HIGH_HZ), (16384, 40.0, 260.0))
        ]
        quarters = np.arange(0, _OPENING_BARS * ear.bar, 0.25) + 0.125
        starts = np.array([at for at, _, _ in score.chords])
        sounding = np.searchsorted(starts, quarters, side="right") - 1
        self.quarters = quarters[sounding >= 0]
        chords = [score.chords[each] for each in sounding[sounding >= 0]]
        self.written = [
            np.array([_shape(classes) for _, classes, _ in chords]),
            np.array([_shape((bass,)) for _, _, bass in chords]),
        ]

    @staticmethod
    def _unit(levels: np.ndarray) -> np.ndarray:
        levels = levels - levels.mean(axis=1, keepdims=True)
        return levels / (np.linalg.norm(levels, axis=1, keepdims=True) + 1e-9)

    def fit(self, opens_on: float) -> float:
        at = self.seconds_of(self.quarters - opens_on)
        hops = np.clip(np.round(at * RATE / _CHORD_HOP).astype(int), 0, len(self.heard[0]) - 1)
        return float(
            sum(
                (heard[hops] * written).sum(axis=1).mean()
                for heard, written in zip(self.heard, self.written, strict=True)
            )
        )


def _chords_agree(harmony: _Harmony, places: np.ndarray, level: np.ndarray, best: float) -> bool:
    """Whether the chords favour ``best`` over every other place where the notes nearly match."""
    close = places[level >= _CLOSE * level.max()]
    rivals = [float(each) for each in close if abs(each - best) > _APART]
    fit = harmony.fit(best)
    return fit > 0 and all(fit >= _CHORDS_STAND_OUT * harmony.fit(each) for each in rivals)


def _kick_at(mono: np.ndarray, times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The kick's rise at each of ``times``, and which of them fall inside the audio."""
    levels = _levels(mono, _WINDOW, HOP, _KICK_LOW_HZ, _KICK_HIGH_HZ)
    level = np.log1p(np.square(levels).sum(axis=1))
    rise = np.maximum(np.diff(level, prepend=level[:1]), 0)
    hops = np.round(times * RATE / HOP).astype(int)
    inside = (hops >= 0) & (hops < rise.size)
    hops = np.clip(hops, 0, rise.size - 1)
    around = np.max([rise[np.clip(hops + each, 0, rise.size - 1)] for each in range(-3, 4)], axis=0)
    return around * inside, inside


def kick_agrees(mono: np.ndarray, beats: np.ndarray) -> bool:
    """Whether the kick drum comes in most on the first of each row of ``beats``.

    ``beats`` holds the seconds of every beat, one bar a row.
    """
    rise, inside = _kick_at(mono, beats)
    accent = rise.sum(axis=0) / np.maximum(inside.sum(axis=0), 1)
    return accent[0] > 0 and int(accent.argmax()) == 0


def kick_prefers(mono: np.ndarray, ours: np.ndarray, theirs: np.ndarray) -> bool:
    """Whether the kick drum comes in far more at the times ``ours`` than at ``theirs``."""
    (here, inside), (there, within) = _kick_at(mono, ours), _kick_at(mono, theirs)
    mine = here.sum() / max(inside.sum(), 1)
    return mine > 0 and mine >= _KICK_PREFERS * there.sum() / max(within.sum(), 1)


def match_score(
    mono: np.ndarray, score: Score, seconds_of: Callable[[np.ndarray], np.ndarray]
) -> Match | None:
    """Where ``mono`` plays ``score``, or None when the score has too few notes to tell.

    ``seconds_of`` gives the time of a place counted in quarter notes from the audio's start.
    """
    ear = _Ear(mono, score, seconds_of) if score.notes else None
    if ear is None or ear.bars(0, _OPENING_BARS).sum() < _FEW_NOTES:
        return None
    opening = ear.bars(0, _OPENING_BARS)
    places = np.arange(-ear.bar / 2, 2 * ear.bar, _STEP)
    level = ear.heard(opening, places)
    opens_on, usual, stands_out = _best(places, level, _APART)
    in_bar = np.abs((places - opens_on + ear.bar / 2) % ear.bar - ear.bar / 2)
    elsewhere = level[in_bar > _APART]
    bar_stands_out = usual / max(float(elsewhere.max()), 1e-9)
    chords_agree = bool(score.chords) and _chords_agree(
        _Harmony(ear, mono, score), places, level, opens_on
    )
    slips = []
    for _, first, end in score.sections:
        notes = ear.bars(first, min(end, first + _SECTION_BARS))
        if notes.sum() < _SECTION_NOTES:
            # A section with no melody of its own starts where the one before it ends.
            notes = ear.bars(max(0, first - _SECTION_BARS), first)
        slips.append(_slip(ear, notes, opens_on, usual))
    agrees = _agreement(ear, opens_on)
    return Match(opens_on, stands_out, bar_stands_out, agrees, tuple(slips), chords_agree)
