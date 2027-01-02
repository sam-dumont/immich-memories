"""Loop one song onto itself for a film that outlasts it, on its own bar lines.

A library song is about 90 seconds and ends on an outro, so a longer film plays it again
from somewhere inside it. The loop leaves the song on a bar line before its outro and
re-enters it on an earlier bar line, a whole number of bars back, at the pair of bar lines
whose surroundings sound most alike in level, rhythm and harmony. The bar count is taken
from the grid the whole song keeps to (`steady_beat`): a tempo read a few percent off, or at
two thirds of the real one, used to cut mid-bar.

Whole bars keep the beat unbroken across every seam, and the loop keeps the beats it was made
on: each one plays again where its bar does, so the film's cuts can land on all of them. Read
again from the longer file, a song whose beat is only just clear could lose every one.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.audio.audio_hops import HOP, RATE
from immich_memories.audio.beat_grid import attack_envelope, beats_on
from immich_memories.audio.steady_beat import BeatGrid, beat_grid_of

logger = logging.getLogger(__name__)

# Half the crossfade at a seam: long enough to hide the splice, short enough not to be heard.
_HALF_FADE = int(0.15 * RATE)
_FADE_OUT_SECONDS = 2.0
# The song has ended once it stays this far under its own usual level.
_OUTRO_DB = 6.0
# What counts as sound, against the song's own loudest sample: a take may come out very quiet.
_SOUND = 10 ** (-45 / 20)
_BEATS_PER_BAR = 4
# A whole number of bars whether the beat was read at its own tempo or at twice it.
_LOOP_BEATS = 2 * _BEATS_PER_BAR
# Beats compared on each side of the two bar lines.
_CONTEXT_BEATS = 8
# A loop shorter than this share of the song would be heard as a loop.
_LEAST_SHARE = 0.4
_BANDS = 24


@dataclass(frozen=True)
class SongLoop:
    """Where a song loops, in samples, and the seconds of the beats it was found on."""

    start: int
    end: int
    # How alike the waveform is at both bar lines (0 to 1): the shape of the crossfade.
    alike: float = 0.0
    beats: tuple[float, ...] = ()
    period: float = 0.0


@dataclass(frozen=True)
class LoopedSong:
    """A song looped for a film, its beats and the part that repeats, in seconds."""

    path: Path
    beats: tuple[float, ...] = ()
    period: float = 0.0
    loop: tuple[float, float] = (0.0, 0.0)

    def _times_again(self, times: Sequence[float], seconds: float) -> list[tuple[int, float]]:
        """Each time's original index and where it plays, including every repeat."""
        # Half a beat early, so the bar line at the loop's end counts once, on the return.
        start, end = (at - self.period / 2 for at in self.loop)
        length = self.loop[1] - self.loop[0]
        played = [(i, at) for i, at in enumerate(times) if at < end]
        again = [(i, at) for i, at in played if at >= start]
        for turn in range(1, int(seconds / length) + 2):
            played.extend((i, at + turn * length) for i, at in again)
        return [(i, at) for i, at in played if at < seconds]

    def repeated_map(self, mapped: dict[str, Any], seconds: float) -> dict[str, Any]:
        """Play the track's beats, bars and sections again where the audio repeats."""
        if self.loop == (0.0, 0.0):
            return mapped
        beats = [at for _, at in self._times_again(mapped["beats"], seconds)]
        bars = mapped["bars"]
        lines = self._times_again([bar["downbeat"] for bar in bars], seconds)
        sections = mapped["sections"]
        starts = self._times_again([section["start"] for section in sections], seconds)
        ends = [at for _, at in starts[1:]] + [seconds]
        return mapped | {
            "beats": beats,
            "bars": [
                bars[i] | {"number": number, "downbeat": at}
                for number, (i, at) in enumerate(lines, 1)
            ],
            "sections": [
                sections[i] | {"start": at, "end": ends[n]} for n, (i, at) in enumerate(starts)
            ],
        }


def loop_track(track: Path, target_duration: float, output_path: Path) -> LoopedSong:
    """Write ``target_duration`` seconds of one song, looped onto itself.

    The song opens as it was written and the last pass is cut wherever the film ends, with
    the usual tail fade: no outro is heard inside the film.
    """
    audio = decode_stereo(track)
    if not audio.any():
        raise ValueError("loop_track needs a track with sound")
    loop = find_loop(audio)
    target = round(target_duration * RATE)
    looped = _repeated(audio, loop, target)
    _finish(looped)
    write_wav(looped, output_path)
    logger.info(
        "The music loops every %.1f s, from %.1f s back to %.1f s, on its bar lines",
        (loop.end - loop.start) / RATE,
        loop.end / RATE,
        loop.start / RATE,
    )
    song = LoopedSong(output_path, period=loop.period, loop=(loop.start / RATE, loop.end / RATE))
    return replace(
        song, beats=tuple(at for _, at in song._times_again(loop.beats, target_duration))
    )


def cut_track(track: Path, target_duration: float, output_path: Path) -> Path:
    """Write the first ``target_duration`` seconds of one song, with the usual tail fade."""
    trimmed = _padded(decode_stereo(track), 0, round(target_duration * RATE))
    _finish(trimmed)
    write_wav(trimmed, output_path)
    return output_path


def plays_for(track: Path) -> float:
    """Seconds a track plays before its outro."""
    return song_end(decode_stereo(track)) / RATE


def song_end(audio: np.ndarray) -> int:
    """The sample where the song stops playing at its own level: its outro, fade or silence."""
    window = RATE // 2
    count = audio.shape[0] // window
    if count < 4:
        return int(audio.shape[0])
    level = _decibels(audio[: count * window].reshape(count, -1))
    playing = np.flatnonzero(level > np.median(level) - _OUTRO_DB)
    return int((playing[-1] + 1) * window)


def find_loop(audio: np.ndarray) -> SongLoop:
    """The two bar lines of a song that follow each other best."""
    mono = audio.mean(axis=1)
    if mono.size < 8 * RATE or not mono.any():
        return _whole_song(audio)
    grid = beat_grid_of(mono, attack_envelope(mono))
    beats, period = beats_on(grid, mono)
    pair = _best_pair(mono, grid, int(np.sum(grid.beats * HOP < song_end(audio))))
    if pair is None:
        return replace(_whole_song(audio), beats=beats, period=period)
    first, last = pair
    start = round(grid.beats[first] * HOP)
    end, alike = _aligned(mono, start, round(grid.beats[last] * HOP))
    return SongLoop(start, end, alike, beats, period)


def _whole_song(audio: np.ndarray) -> SongLoop:
    """A song too short to choose bar lines in: all of it, from its first sound to its last."""
    level = np.abs(audio).max(axis=1)
    sound = np.flatnonzero(level > _SOUND * level.max())
    return SongLoop(int(sound[0]), int(sound[-1]) + 1)


def _best_pair(mono: np.ndarray, grid: BeatGrid, count: int) -> tuple[int, int] | None:
    """The bar lines to loop between, among the song's first ``count`` beats.

    Each pair is judged by how far the music around one bar line is from the music around
    the other, before and after it, against how far any two beats of the song usually are.
    A longer loop is preferred a little, so a film hears fewer seams.
    """
    context = min(_CONTEXT_BEATS, count // 10)
    least = max(_LOOP_BEATS, int(_LEAST_SHARE * count))
    if context < 2 or count - 2 * context < least:
        return None
    features = _beat_features(mono, np.round(grid.beats[:count]).astype(int))
    apart = np.abs(features[:, None, :] - features[None, :, :]).mean(axis=2)
    usual = float(np.median(apart)) or 1.0

    def cost(pair: tuple[int, int]) -> float:
        first, last = pair
        around = [apart[first + k, last + k] for k in range(-context, context)]
        return float(np.mean(around)) / usual + 0.2 * (1 - (last - first) / count)

    pairs = [
        (first, last)
        for first in range(context, count - context - least + 1)
        if first % _BEATS_PER_BAR == grid.downbeat
        for last in range(first + _LOOP_BEATS, count - context + 1, _LOOP_BEATS)
        if last - first >= least
    ]
    # Where the beat is heard on both sides of the seam, if the song has such a pair.
    heard = [
        pair for pair in pairs if grid.clear[[pair[0] - 1, pair[0], pair[1] - 1, pair[1]]].all()
    ]
    return min(heard or pairs, key=cost, default=None)


def _beat_features(mono: np.ndarray, hops: np.ndarray) -> np.ndarray:
    """Loudness per band in each half of each beat, in dB: level, rhythm and harmony, cheaply."""
    frame = 4 * HOP
    windows = np.lib.stride_tricks.sliding_window_view(mono, frame)[::HOP]
    spectrum = np.concatenate(
        [
            np.abs(np.fft.rfft(windows[at : at + 1024] * np.hanning(frame), axis=1))
            for at in range(0, len(windows), 1024)
        ]
    )
    edges = np.unique(np.geomspace(2, spectrum.shape[1], _BANDS + 1).astype(int))
    bands = np.square(np.add.reduceat(spectrum, edges[:-1], axis=1))
    level = 10 * np.log10(np.maximum(bands, bands.max() * 1e-7))
    beat = round(float(np.median(np.diff(hops))))
    halves = [
        [
            level[min(at, len(level) - 1) : max(at + beat // 2, 1)].mean(axis=0)
            for at in (int(hop), int(hop) + beat // 2)
        ]
        for hop in hops
    ]
    return np.array(halves).reshape(hops.size, -1)


def _aligned(mono: np.ndarray, start: int, end: int) -> tuple[int, float]:
    """``end`` moved by a few milliseconds to where the waveform repeats, and how alike it is.

    The two bar lines are a whole number of bars apart already. Music that repeats exactly is
    lined up to the sample, so the crossfade doesn't thin it; music that doesn't stays put.
    """
    half = RATE // 4
    lag, alike = _best_lag(
        _padded(mono[:, None], start - half, start + half)[:, 0],
        _padded(mono[:, None], end - half, end + half)[:, 0],
        RATE // 200,
    )
    return (end + lag, alike) if alike > 0.5 else (end, max(alike, 0.0))


def _best_lag(first: np.ndarray, second: np.ndarray, reach: int) -> tuple[int, float]:
    """The shift of ``second`` within ``reach`` that matches ``first`` best, and the match."""
    a = first[reach:-reach]
    scores = []
    for lag in range(-reach, reach + 1):
        b = second[reach + lag : second.size - reach + lag]
        size = float(np.linalg.norm(a) * np.linalg.norm(b))
        scores.append(float(a @ b) / size if size else 0.0)
    # On a tie, the smallest shift.
    best = max(range(len(scores)), key=lambda i: (scores[i], -abs(i - reach)))
    return best - reach, scores[best]


def _repeated(audio: np.ndarray, loop: SongLoop, target: int) -> np.ndarray:
    """The song to its loop's end, then the loop again until ``target`` samples."""
    half = min(_HALF_FADE, (loop.end - loop.start) // 4)
    rise = np.linspace(0, 1, 2 * half, dtype=np.float32)[:, None]
    # The same waveform on both sides adds up as it is; different ones would dip midway.
    level = 1 / np.sqrt(rise**2 + (1 - rise) ** 2 + 2 * loop.alike * rise * (1 - rise))
    seam = (
        _padded(audio, loop.end - half, loop.end + half) * (1 - rise)
        + _padded(audio, loop.start - half, loop.start + half) * rise
    ) * level
    body = _padded(audio, loop.start + half, loop.end - half)
    parts = [_padded(audio, 0, loop.end - half)]
    length = parts[0].shape[0]
    while length < target:
        parts += [seam, body]
        length += seam.shape[0] + body.shape[0]
    return np.concatenate(parts)[:target]


def _decibels(windows: np.ndarray) -> np.ndarray:
    return 20 * np.log10(np.sqrt(np.square(windows).mean(axis=1)) + 1e-6)


def _padded(audio: np.ndarray, start: int, end: int) -> np.ndarray:
    """``audio[start:end]``, zero-_padded where the range runs off either edge."""
    out = np.zeros((end - start, audio.shape[1]), dtype=np.float32)
    lo, hi = max(start, 0), min(end, audio.shape[0])
    if hi > lo:
        out[lo - start : hi - start] = audio[lo:hi]
    return out


def _finish(audio: np.ndarray) -> None:
    """A click-free start and the same two-second tail fade the other music paths use."""
    fade_in = min(int(0.05 * RATE), audio.shape[0])
    audio[:fade_in] *= np.linspace(0, 1, fade_in, dtype=np.float32)[:, None]
    fade_out = min(int(_FADE_OUT_SECONDS * RATE), audio.shape[0])
    audio[-fade_out:] *= np.linspace(1, 0, fade_out, dtype=np.float32)[:, None]


def decode_stereo(path: Path) -> np.ndarray:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-ac",
            "2",
            "-ar",
            str(RATE),
            "-",
        ],
        capture_output=True,
        check=True,
        timeout=300,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def write_wav(audio: np.ndarray, output_path: Path) -> None:
    pcm = np.clip(audio, -1.0, 1.0).astype("<f4").tobytes()
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ac",
            "2",
            "-ar",
            str(RATE),
            "-i",
            "-",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ],
        input=pcm,
        capture_output=True,
        check=True,
        timeout=300,
    )
