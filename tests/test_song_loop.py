"""A song looped for a longer film meets itself on a bar line, and its beats run on across the seam."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.beat_grid import attack_envelope, beats_in, music_beats
from immich_memories.audio.song_loop import find_loop, loop_track, song_end

RATE = 48_000
# Not a whole number of hops per beat, as real songs aren't.
BPM = 97.3
BEAT = 60 / BPM
BAR = 4 * BEAT
FIRST_BEAT = 0.21
SONG_SECONDS = 80.0
OUTRO_AT = 70.0
CHORDS = ((220.0, 277.2), (246.9, 311.1), (196.0, 246.9), (164.8, 207.7))


def _song(seconds: float = SONG_SECONDS, *, outro_at: float = OUTRO_AT, drums: bool = True):
    """Four bars quiet, then a four-chord round over drums, then a long fade."""
    t = np.arange(int(seconds * RATE)) / RATE
    song = np.zeros(t.size)
    for bar in range(-1, int(seconds / BAR) + 1):
        inside = (t >= FIRST_BEAT + bar * BAR) & (t < FIRST_BEAT + (bar + 1) * BAR)
        for hz in CHORDS[bar % 4]:
            song[inside] += 0.06 * np.sin(2 * np.pi * hz * t[inside])
    if drums:
        hit = np.random.default_rng(3).uniform(-1, 1, int(0.01 * RATE))
        for beat in range(int((seconds - FIRST_BEAT) / BEAT)):
            at = int((FIRST_BEAT + beat * BEAT) * RATE)
            part = song[at : at + hit.size]
            part += (0.75 if beat % 4 == 0 else 0.45) * hit[: part.size]
    song[t < FIRST_BEAT + 4 * BAR] *= 0.3
    fading = t > outro_at
    song[fading] *= np.maximum(1 - (t[fading] - outro_at) / 6, 0)
    return song.astype(np.float32)


def _write(path: Path, mono: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        handle.writeframes((np.repeat(mono[:, None], 2, axis=1) * 32767).astype("<i2").tobytes())
    return path


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
    return np.frombuffer(frames, dtype="<i2").reshape(-1, 2).mean(axis=1) / 32767


def _stereo(mono: np.ndarray) -> np.ndarray:
    return np.repeat(mono[:, None], 2, axis=1)


@pytest.fixture(scope="module")
def looped(tmp_path_factory) -> tuple[np.ndarray, tuple[float, ...], float]:
    """The song looped to 220 s: its samples, its beats and their period."""
    folder = tmp_path_factory.mktemp("loop")
    track = _write(folder / "song.wav", _song())
    looped = loop_track(track, 220.0, folder / "looped.wav").path
    beats, period = music_beats(looped)
    return _read(looped), beats, period


def test_the_loop_is_whole_bars_between_two_bar_lines_before_the_outro() -> None:
    loop = find_loop(_stereo(_song()))

    bars = (loop.end - loop.start) / RATE / BAR
    assert bars == pytest.approx(round(bars), abs=0.005)
    into_bar = ((loop.start / RATE - FIRST_BEAT) / BAR) % 1
    assert min(into_bar, 1 - into_bar) < 0.01
    # The chords come back in their own order: the round is four bars long.
    assert round(bars) % 4 == 0
    assert loop.end / RATE < OUTRO_AT


def test_the_film_hears_no_intro_outro_or_gap_again(looped) -> None:
    samples, _beats, _period = looped
    assert samples.size == 220 * RATE
    bar = int(BAR * RATE)
    after_intro = samples[int((FIRST_BEAT + 5 * BAR) * RATE) : 217 * RATE]
    level = [
        np.sqrt(np.mean(after_intro[at : at + bar] ** 2))
        for at in range(0, after_intro.size - bar, bar)
    ]
    assert min(level) > 0.8 * np.median(level)
    assert max(level) < 1.2 * np.median(level)


def test_the_beats_run_on_across_every_seam_and_sit_on_the_music(looped) -> None:
    samples, beats, period = looped

    assert period == pytest.approx(BEAT, rel=0.02)
    assert beats[-1] > 220 - 2 * BEAT
    assert np.abs(np.diff(beats) - BEAT).max() < 0.03
    attacks = attack_envelope(samples.astype(np.float32))
    heard = [
        attacks[max(int(b * RATE / 512) - 3, 0) : int(b * RATE / 512) + 4].max() for b in beats[:-4]
    ]
    assert np.mean(np.array(heard) > 5 * np.median(attacks)) > 0.95


def test_the_loop_carries_the_songs_own_beats_to_the_films_end(looped, tmp_path) -> None:
    """The same beats as heard in the looped file, without listening to it again."""
    _samples, heard, _period = looped
    track = _write(tmp_path / "song.wav", _song())

    song = loop_track(track, 220.0, tmp_path / "looped.wav")

    assert song.period == pytest.approx(BEAT, rel=0.005)
    assert np.abs(np.diff(song.beats) - BEAT).max() < 0.03
    assert song.beats[-1] > 220 - 2 * BEAT and song.beats[-1] < 220
    apart = [np.abs(np.array(song.beats) - beat).min() for beat in heard]
    assert max(apart) < 0.02


def test_a_song_without_a_beat_still_loops(tmp_path: Path) -> None:
    track = _write(tmp_path / "pads.wav", _song(drums=False))

    loop_track(track, 150.0, tmp_path / "looped.wav")

    samples = _read(tmp_path / "looped.wav")
    second = [
        np.sqrt(np.mean(samples[at : at + RATE] ** 2)) for at in range(20 * RATE, 147 * RATE, RATE)
    ]
    assert min(second) > 0.4 * np.median(second)


def test_a_very_short_song_repeats_whole(tmp_path: Path) -> None:
    track = _write(tmp_path / "short.wav", _song(4.0, outro_at=9.0))

    loop_track(track, 15.0, tmp_path / "looped.wav")

    assert _read(tmp_path / "looped.wav").size == 15 * RATE


def test_silence_cannot_be_looped(tmp_path: Path) -> None:
    track = _write(tmp_path / "silence.wav", np.zeros(5 * RATE))

    with pytest.raises(ValueError, match="with sound"):
        loop_track(track, 15.0, tmp_path / "looped.wav")


def test_a_song_ends_where_it_leaves_its_own_level() -> None:
    assert song_end(_stereo(_song())) / RATE == pytest.approx(OUTRO_AT + 3, abs=1.5)


@pytest.mark.parametrize("minutes", [2.5, 15])
def test_a_long_song_keeps_its_beat_to_the_end(minutes: float) -> None:
    """A tempo search a quarter of a percent coarse smeared a steady beat away over minutes."""
    seconds = int(minutes * 60)
    rng = np.random.default_rng(5)
    mono = 0.05 * rng.standard_normal(seconds * RATE).astype(np.float32)
    hit = (
        0.3
        * rng.uniform(-1, 1, 1200).astype(np.float32)
        * np.linspace(1, 0, 1200, dtype=np.float32)
    )
    beats_at = np.arange(FIRST_BEAT, seconds - 0.1, 60 / 115.75)
    for at in (beats_at * RATE).astype(int):
        mono[at : at + 1200] += hit

    beats, _period = beats_in(mono)

    assert beats, "a steady beat is a clear beat at any length"
    assert beats[-1] > seconds - 5
    off = [np.min(np.abs(beats_at - beat)) for beat in beats[:: len(beats) // 50]]
    assert max(off) < 0.03
