"""Where the music waits between two clips, from what FFmpeg hears in the film."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.clip_sound import gap_filter, short_gaps

RATE = 48000


def _film(path: Path, sounds: list[tuple[float, float]], seconds: float) -> Path:
    time = np.arange(int(seconds * RATE)) / RATE
    heard = np.any([(time >= start) & (time < end) for start, end in sounds], axis=0)
    samples = 0.3 * np.sin(2 * np.pi * 500 * time) * heard
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes((samples * 32767).astype("<i2").tobytes())
    return path


def test_only_a_short_silence_between_two_sounds_is_a_gap(tmp_path: Path) -> None:
    film = _film(tmp_path / "film.wav", [(3, 5), (6, 8), (12, 14)], 16)

    ((start, end),) = short_gaps(film, "", 0.02, 16)

    assert (start, end) == pytest.approx((5, 6), abs=0.05)


def test_a_film_without_sound_has_no_gaps(tmp_path: Path) -> None:
    film = _film(tmp_path / "film.wav", [(0, 0)], 6)

    assert short_gaps(film, "", 0.02, 6) == []


def test_a_film_nothing_can_be_heard_in_still_gets_its_music(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    broken = tmp_path / "film.mp4"
    broken.write_bytes(b"not a film")

    assert short_gaps(broken, "", 0.02, 6) == []
    assert "Could not find where the clips' sound plays" in caplog.text


def test_no_gaps_leave_the_sound_alone() -> None:
    assert gap_filter([]) == "anull"
