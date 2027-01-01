"""Which beat opens a bar, from the song's chords and bass.

The drums place the beat, but a kick as loud on three as on one says nothing about which of the
two opens the bar (`steady_beat`). Chords and bass notes mostly change on bar lines, so they are
asked which of the two they favour. Each clue alone was wrong on about as many real songs as it
put right: a riff moves inside the bar, and some songs change chord on three as well. So the bar
only moves when all of them agree.

With the snare on two and four, the choice stays between one and three. A chord played early
could drag the bar back by one beat. Without that backbeat, any beat can open the bar if all
six readings put it ahead of the other three.

A song without a clear beat is not asked (`steady_beat.beat_grid_of`): on a solo piano, moving the
bar made its loop worse to the ear.
"""

from __future__ import annotations

import numpy as np

from immich_memories.audio.audio_hops import RATE, hop_spectra

# Long enough to tell bass notes apart, read every few hops: chords hold for beats.
_WINDOW = 8192
_EVERY = 4
# MIDI notes, E1 to C6. Bass and chords share a few in the middle.
_NOTES = np.arange(28, 85)
_BASS, _CHORDS = _NOTES <= 52, _NOTES >= 45
# How many beats are compared on each side of a beat.
_SPANS = (1, 2, 4)
_BAR = 4
_FEWEST_BARS = 4


def bar_by_harmony(
    mono: np.ndarray, beats: np.ndarray, period: float, backbeat: bool, downbeat: int
) -> int:
    """Keep the drums' ``downbeat`` unless chords and bass agree on another beat.

    A ``backbeat`` rules out moving by a single beat.
    ``beats`` and ``period`` are in hops, as in `steady_beat.BeatGrid`.
    """
    notes = _notes_per_beat(mono, np.append(beats, beats[-1] + period))
    chords, bass = _by_pitch_class(notes, _CHORDS), _by_pitch_class(notes, _BASS)
    chords = np.log1p(chords / (chords.mean() + 1e-9))
    # A bass note counts the same however loud it is played.
    bass = bass / (bass.max(axis=1, keepdims=True) + 1e-9)
    changes = np.array(
        [_above_its_bar(_change(heard, span)) for heard in (chords, bass) for span in _SPANS]
    )
    if not backbeat:
        # Only the first row's strongest beat can win every row. A tie rules it out too.
        candidate = int(changes[0].argmax())
        others = np.arange(_BAR) != candidate
        if candidate != downbeat and (changes[:, candidate, None] > changes[:, others]).all():
            return candidate
    other = (downbeat + _BAR // 2) % _BAR
    return other if (changes[:, other] > changes[:, downbeat]).all() else downbeat


def _notes_per_beat(mono: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """How loud each note sounds between each of ``edges`` and the next."""
    pitch = 69 + 12 * np.log2(np.maximum(np.fft.rfftfreq(_WINDOW, 1 / RATE), 1) / 440)
    spread = (np.round(pitch)[:, None] == _NOTES).astype(np.float32)
    # Half a window of silence, so each spectrum is centred on its hop.
    centred = np.pad(mono, _WINDOW // 2)
    level = np.concatenate([power @ spread for power in hop_spectra(centred, _WINDOW, _EVERY)])
    at = np.clip(np.round(edges / _EVERY).astype(int), 0, len(level))
    return np.diff(_running(np.sqrt(level))[at], axis=0) / np.maximum(np.diff(at), 1)[:, None]


def _by_pitch_class(notes: np.ndarray, within: np.ndarray) -> np.ndarray:
    return notes[:, within] @ np.eye(12)[_NOTES[within] % 12]


def _running(rows: np.ndarray) -> np.ndarray:
    """The sum of the rows before each one, and of them all."""
    return np.concatenate([np.zeros((1, rows.shape[1])), np.cumsum(rows, axis=0, dtype=float)])


def _change(notes: np.ndarray, span: int) -> np.ndarray:
    """For each beat, how unlike the ``span`` beats before it the ``span`` from it on sound."""
    total = _running(notes)
    at = np.arange(span, len(notes) - span + 1)
    before, after = total[at] - total[at - span], total[at + span] - total[at]
    size = np.linalg.norm(before, axis=1) * np.linalg.norm(after, axis=1)
    change = np.full(len(total), np.nan)
    change[at] = 1 - (before * after).sum(axis=1) / (size + 1e-9)
    return change[:-1]


def _above_its_bar(change: np.ndarray) -> np.ndarray:
    """How far each beat of four stands above its bar, in standard errors over the bars."""
    bars = change[: change.size // _BAR * _BAR].reshape(-1, _BAR)
    bars = bars[~np.isnan(bars).any(axis=1)]
    if len(bars) < _FEWEST_BARS:
        return np.zeros(_BAR)
    above = bars - bars.mean(axis=1, keepdims=True)
    return above.mean(axis=0) / (above.std(axis=0, ddof=1) / np.sqrt(len(bars)) + 1e-9)
