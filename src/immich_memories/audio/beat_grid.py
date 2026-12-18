"""Tempo picked so the photo cut cadence lands on whole beats.

The pipeline decides its cuts before it has any music: clips are chosen for
content, and photos get a fixed screen time. So the music adapts to the cuts
rather than the other way round — we ask the generator for a tempo whose beat
divides the photo cadence exactly, instead of moving cuts to fit a track.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# Onsets are read per hop of this many samples: about 11 ms at 48 kHz.
HOP = 512
_RATE = 48_000
# The beat comb at its best phase must catch this many times the onset energy it
# catches at a typical phase. Bundled tracks measure 12 to 37; noise and a held
# note, 1.6 to 1.8.
_CLEAR_BEAT = 4.0
_SLOWEST_PULSE = 80.0
# Spectrum window for the onsets: 43 ms, fine enough for a drum hit, long enough for a kick.
_WINDOW = 2048
# Hops from a window's start to where its onset is heard (set against a click track).
_CENTRE_HOPS = 3
_HOPS_PER_SECOND = _RATE / HOP
# How far, in octaves, a generated track's tempo may sit from the one it was asked for.
_ASKED_TEMPO_OCTAVES = 0.1
# How dearly a beat pays for stretching from the one before (Ellis's tightness, as librosa).
_TIGHTNESS = 100.0

# How far the tempo may be pulled to reach a whole-beat cadence. Alignment is
# worth a nudge, not a mood: short photos are a whole beat only at tempos that
# would turn a serene track into a dance one.
_MAX_TEMPO_SHIFT = 0.15


def beat_aligned_bpm(
    natural_bpm: float,
    cadence_seconds: float,
    tempo_range: tuple[int, int],
) -> int:
    """Nearest tempo to ``natural_bpm`` whose beat divides ``cadence_seconds``.

    Only tempos where the cadence is a whole number of beats are considered, so
    a photo lasts exactly N beats and every cut in a run of photos falls on the
    same grid. Stays inside the style's own tempo range and within a short reach
    of the mood's own tempo; where neither holds, the mood wins and the natural
    tempo is returned unchanged.
    """
    if cadence_seconds <= 0 or natural_bpm <= 0:
        return int(round(natural_bpm))

    low, high = tempo_range
    beats = _beats_per_cadence(natural_bpm, cadence_seconds)
    span = natural_bpm * _MAX_TEMPO_SHIFT
    candidates = [
        n
        for n in (beats, beats + 1)
        if n >= 1
        and low <= _bpm_for(n, cadence_seconds) <= high
        and abs(_bpm_for(n, cadence_seconds) - natural_bpm) <= span
    ]
    if not candidates:
        return int(round(natural_bpm))

    best = min(candidates, key=lambda n: abs(_bpm_for(n, cadence_seconds) - natural_bpm))
    return int(round(_bpm_for(best, cadence_seconds)))


def _beats_per_cadence(bpm: float, cadence_seconds: float) -> int:
    return int(cadence_seconds * bpm / 60.0)


def _bpm_for(beats: int, cadence_seconds: float) -> float:
    return 60.0 * beats / cadence_seconds


def music_beats(path: Path, bpm: float | None) -> tuple[tuple[float, ...], float]:
    """Seconds of each beat in a music bed, and the beat's length; nothing without a clear beat.

    ``bpm`` is the tempo a generated track was asked for, if known; without it the tempo
    is read from the music itself.
    """
    from immich_memories.audio.audio_decode import decode_mono_float

    mono = decode_mono_float(path, _RATE)
    if mono is None or mono.size < _RATE:
        return (), 0.0
    return beats_in(mono, bpm)


def pulse_tempo(bpm: float) -> float:
    """The tempo folded by octaves into 80 to 160 BPM, where a cut feels the beat.

    A tempo reader often hears half time (a 125 BPM track read as 63). Cuts are moved by
    up to a beat, so a beat read twice as long would move them twice as far.
    """
    while bpm < _SLOWEST_PULSE:
        bpm *= 2
    while bpm >= 2 * _SLOWEST_PULSE:
        bpm /= 2
    return bpm


def beats_in(mono: np.ndarray, bpm: float | None) -> tuple[tuple[float, ...], float]:
    """``music_beats`` on decoded mono samples at 48 kHz."""
    onset = onset_envelope(mono)
    if onset.size < 8 * _HOPS_PER_SECOND:
        return (), 0.0
    read = 60.0 * _HOPS_PER_SECOND / tempo_period(onset, bpm)
    attacks = attack_envelope(mono)
    strength = 0.0
    for tempo in dict.fromkeys((pulse_tempo(read), read)):
        # Some styles (drum and bass) only hold a clear pulse at the tempo they were read at.
        period = 60.0 * _HOPS_PER_SECOND / tempo
        strength = _pulse_strength(attacks, period)
        if strength >= _CLEAR_BEAT:
            beats = track_beats(onset, period)
            seconds = tuple(float(hop) / _HOPS_PER_SECOND for hop in beats)
            return seconds, period / _HOPS_PER_SECOND
    logger.info("No clear beat in the music (%.1f): its cuts stay where they are", strength)
    return (), 0.0


def _pulse_strength(attacks: np.ndarray, period: float) -> float:
    """How far a beat comb at its best phase stands above one at a typical phase.

    Whether the music has a pulse at all is heard in its attacks, which any instrument
    marks sharply; where each beat sits is read from ``onset_envelope``.
    """
    period, _phase = fit_beat_grid(attacks, period)
    ticks = np.arange(0, attacks.size - period, period)
    caught = [
        attacks[np.round(ticks + p).astype(int) % attacks.size].mean() for p in np.arange(0, period)
    ]
    typical, best = float(np.median(caught)), float(max(caught))
    if typical > 0:
        return best / typical
    # Hits over silence: nothing at all between the beats.
    return float("inf") if best > 0 else 0.0


def tempo_period(onset: np.ndarray, bpm: float | None) -> float:
    """The beat's length in hops: where the onsets repeat most, near ``bpm`` or else near 120.

    A tempo asked of the generator is held to within a few percent; a track's own tempo
    may be anything, with a soft pull towards a walking pace.
    """
    centred = onset - onset.mean()
    spectrum = np.fft.rfft(centred, 2 * centred.size)
    repeats = np.fft.irfft(np.abs(spectrum) ** 2)[: centred.size]
    lags = np.arange(int(_HOPS_PER_SECOND / 4), int(_HOPS_PER_SECOND * 1.5))
    lags = lags[lags < repeats.size]
    tempos = 60.0 * _HOPS_PER_SECOND / lags
    width = _ASKED_TEMPO_OCTAVES if bpm else 1.0
    prior = np.exp(-0.5 * (np.log2(tempos / (bpm or 120.0)) / width) ** 2)
    return float(lags[int(np.argmax(np.maximum(repeats[lags], 0) * prior))])


def track_beats(onset: np.ndarray, period: float) -> np.ndarray:
    """Hops of each beat: the chain of onsets about a beat apart that hears the most onset.

    The beat is followed through the whole track rather than laid as one fixed grid: a
    generated track joins several takes and drifts by a few milliseconds a beat, and a
    fixed grid fitted to all of it sat on the off-beat of some of its sections. Each
    step may stretch or shrink the beat, at a cost growing with how far (dynamic
    programming, as in Ellis's beat tracker).
    """
    heard = onset / (onset.std() or 1.0)
    spread = np.arange(-round(period), round(period) + 1)
    local = np.convolve(heard, np.exp(-0.5 * (spread * 32 / period) ** 2), mode="same")
    steps = np.arange(-round(2 * period), -round(period / 2) + 1)
    cost = _TIGHTNESS * np.log(-steps / period) ** 2
    score = local.copy()
    previous = np.full(local.size, -1)
    for hop in range(-steps[-1], local.size):
        before = hop + steps
        usable = before >= 0
        candidates = score[before[usable]] - cost[usable]
        best = int(np.argmax(candidates))
        score[hop] += candidates[best]
        previous[hop] = before[usable][best]
    end = local.size - round(2 * period)
    last = end + int(np.argmax(score[end:]))
    chain = []
    while last >= 0:
        chain.append(last)
        last = int(previous[last])
    beats = np.array(chain[::-1])
    # The chain runs from the track's start to its end; quiet ends hold no beat.
    strong = local[beats] > 0.5 * np.sqrt(np.mean(local[beats] ** 2))
    return beats[int(np.argmax(strong)) : beats.size - int(np.argmax(strong[::-1]))]


def onset_envelope(mono: np.ndarray) -> np.ndarray:
    """Rises in loudness per hop, averaged over bands spaced the way the ear hears pitch.

    The kick and the snare that carry the beat weigh with the hi-hats. A waveform's own
    rise only hears the highs, and in funk or pop the hi-hat plays between the beats,
    so a grid fitted to it sat on the off-beat. Each value sits where its attack is.
    """
    if mono.size < _WINDOW:
        return np.zeros(max(1, mono.size // HOP))
    windows = np.lib.stride_tricks.sliding_window_view(mono.astype(np.float32), _WINDOW)[::HOP]
    taper = np.hanning(_WINDOW).astype(np.float32)
    bands = _mel_bands()
    power = np.concatenate(
        [
            np.square(np.abs(np.fft.rfft(windows[at : at + 1024] * taper, axis=1))) @ bands
            for at in range(0, len(windows), 1024)
        ]
    )
    level = 10 * np.log10(np.maximum(power, 1e-10))
    level = np.maximum(level, level.max() - 80.0)
    rise = np.maximum(np.diff(level, axis=0, prepend=level[:1]), 0).mean(axis=1)
    return np.concatenate([np.zeros(_CENTRE_HOPS), rise])


def _mel_bands() -> np.ndarray:
    """Spectrum bins to 128 triangular bands, evenly spaced on the mel scale up to 11 kHz."""
    freqs = np.fft.rfftfreq(_WINDOW, 1.0 / _RATE)
    mel = np.linspace(0.0, 2595 * np.log10(1 + 11_025 / 700), 130)
    edges = 700 * (10 ** (mel / 2595) - 1)
    low, centre, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    rising = (freqs - low) / (centre - low)
    falling = (high - freqs) / (high - centre)
    return (np.clip(np.minimum(rising, falling), 0, None) * 2 / (high - low)).T.astype(np.float32)


def attack_envelope(mono: np.ndarray) -> np.ndarray:
    """Rises in the waveform's high-frequency energy per hop: sharp, so a pulse stands out."""
    edge = np.diff(mono, prepend=mono[:1])
    frames = edge[: edge.size // HOP * HOP].reshape(-1, HOP)
    energy = np.log1p(1000 * np.sqrt(np.mean(np.square(frames), axis=1)))
    return np.maximum(np.diff(energy, prepend=energy[:1]), 0)


def fit_beat_grid(onset: np.ndarray, period: float) -> tuple[float, float]:
    """The (period, phase) in frames whose beat comb lands on the most onset energy.

    A generated take keeps close to the tempo it was asked for, so the search
    stays within a few percent of it rather than risking a half- or double-time grid.
    """
    best = (period, 0.0, -1.0)
    for candidate in period * np.linspace(0.97, 1.03, 25):
        ticks = np.arange(0, onset.size - candidate, candidate)
        for phase in np.arange(0, candidate, 1.0):
            score = onset[np.round(ticks + phase).astype(int) % onset.size].mean()
            if score > best[2]:
                best = (candidate, phase, score)
    return best[0], best[1]


def snap_to_onset(onset: np.ndarray, frame: float) -> int:
    """The strongest onset within a few frames of a grid line, against slow tempo drift."""
    centre = int(round(frame))
    lo, hi = max(centre - 3, 0), min(centre + 4, onset.size)
    return lo + int(np.argmax(onset[lo:hi]))
