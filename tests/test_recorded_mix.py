"""Recordings of a performance, cut and joined into one soundtrack by the real FFmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.audio_decode import decode_mono_float
from immich_memories.audio.recorded_mix import between_phrases, heard_from, loudness, mix_recordings
from immich_memories.audio.recorded_soundtrack import Piece

_RATE = 48000


def _tone(path: Path, hertz: int, volume: float, seconds: float = 12) -> Path:
    source = f"sine=frequency={hertz}:sample_rate={_RATE}:duration={seconds}"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    subprocess.run([*command, "-af", f"volume={volume}", str(path)], check=True)
    return path


def _db(samples: np.ndarray) -> float:
    return 20 * float(np.log10(np.sqrt(np.mean(samples**2)) + 1e-9))


@pytest.fixture
def soundtrack(tmp_path) -> np.ndarray:
    """A loud recording, then one recorded 20 dB quieter, then a fade of 2 s."""
    files = {
        "loud": _tone(tmp_path / "loud.wav", 440, 1.0),
        "quiet": _tone(tmp_path / "quiet.wav", 1000, 0.1),
    }
    pieces = [Piece("loud", 1, 5), Piece("quiet", 0, 7)]
    out = mix_recordings(pieces, files, tmp_path / "film.wav", ending_seconds=2)
    samples = decode_mono_float(out, _RATE)
    assert samples is not None
    return samples


def test_it_is_as_long_as_its_pieces(soundtrack):
    assert soundtrack.size / _RATE == pytest.approx(12, abs=0.01)


def test_a_quiet_recording_plays_as_loud_as_a_loud_one(tmp_path, soundtrack):
    loud, quiet = (loudness(tmp_path / "film.wav", at, 3) for at in (1, 6))
    assert quiet == pytest.approx(loud, abs=1)


def test_two_recordings_meet_without_a_hole_or_a_bump(soundtrack):
    steady = _db(soundtrack[3 * _RATE : 4 * _RATE])
    across = [
        _db(soundtrack[round(at * _RATE) : round((at + 0.05) * _RATE)])
        for at in np.arange(4.8, 5.6, 0.05)
    ]
    assert min(across) > steady - 4
    assert max(across) < steady + 4


def test_a_recording_used_to_its_last_second_leaves_no_hole(tmp_path):
    files = {"a": _tone(tmp_path / "a.wav", 440, 0.5), "b": _tone(tmp_path / "b.wav", 990, 0.5)}

    out = mix_recordings([Piece("a", 6, 6), Piece("b", 0, 6)], files, tmp_path / "f.wav", 1)

    heard = decode_mono_float(out, _RATE)
    assert heard is not None
    across = [
        _db(heard[round(at * _RATE) : round((at + 0.05) * _RATE)]) for at in (5.9, 5.95, 6, 6.05)
    ]
    assert min(across) > _db(heard[3 * _RATE : 4 * _RATE]) - 6


def test_the_change_falls_in_a_pause_near_the_cut(tmp_path):
    """The first recording rests from 6.2 to 6.6 s; the picture cuts at 6."""
    rests = _tone(tmp_path / "rests.wav", 440, 0.5)
    pause = "volume=enable='between(t,6.2,6.6)':volume=0.01"
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(rests), "-af", pause]
    subprocess.run([*command, str(tmp_path / "a.wav")], check=True)
    files = {"a": tmp_path / "a.wav", "b": _tone(tmp_path / "b.wav", 990, 0.5)}

    first, second = between_phrases(
        [Piece("a", 0, 6), Piece("b", 0, 6)], files, {"a": 12.0, "b": 12.0}
    )

    assert 6.15 <= first.seconds <= 6.35
    # The second recording is as far along as if it had started at the cut.
    assert second.source == pytest.approx(first.seconds - 6)
    assert first.seconds + second.seconds == pytest.approx(12)


def test_it_fades_with_the_ending(soundtrack):
    assert _db(soundtrack[-_RATE // 10 :]) < _db(soundtrack[7 * _RATE : 9 * _RATE]) - 20


def test_the_films_sound_tells_which_second_of_the_recording_it_shows(tmp_path):
    noise = np.random.default_rng(3).normal(0, 0.1, 20 * _RATE).astype(np.float32)

    def written(name: str, samples: np.ndarray) -> Path:
        path = tmp_path / name
        command = ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(_RATE), "-ac", "1"]
        subprocess.run([*command, "-i", "-", str(path)], input=samples.tobytes(), check=True)
        return path

    recording = written("recording.wav", noise)
    silence = np.zeros(3 * _RATE, np.float32)
    film = written("film.wav", np.concatenate([silence, noise[7 * _RATE : 12 * _RATE] * 0.3]))

    assert heard_from(recording, film, 3.0, 5.0) == pytest.approx(7.0, abs=0.01)
    assert heard_from(written("other.wav", noise[::-1].copy()), film, 3.0, 5.0) is None
