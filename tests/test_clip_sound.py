"""Where the music waits between two clips, from what FFmpeg hears in the film."""

from __future__ import annotations

import subprocess
import wave
from dataclasses import astuple
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.clip_sound import Heard, gap_filter, short_gaps, while_heard

RATE = 48000


@pytest.mark.parametrize(
    ("levels", "speech", "expected"),
    [
        ([-28, -28, -20, -20, -28], (), [(1.0, 2.0)]),
        ([-28, -28, -20, -20, -28], ((1.0, 2.0),), []),
        ([-20] * 5, (), []),
        ([], (), []),
        ([-28, -20, -20.1, -28, -28], (), [(0.5, 1.0)]),
        ([-28] * 14 + [-20] * 12, (), [(7.0, 13.0)]),
        ([-28] * 14 + [-20] * 13, (), []),
    ],
    ids=["one second", "speech", "constant", "unheard", "half second", "six seconds", "long"],
)
def test_only_a_short_rise_outside_speech_gets_room(levels, speech, expected):
    from immich_memories.audio.clip_sound import loud_moments

    loudness = [(i / 2, db) for i, db in enumerate(levels)]
    assert loud_moments(loudness, speech) == expected


def test_a_minute_heard_from_partway_through_a_video_keeps_one_continuous_rise():
    from immich_memories.audio.clip_sound import loud_moments

    levels = [(0.506, -30), (1.006, -30), (1.506, -20), (2.006, -20), (2.506, -30)]
    assert loud_moments(levels, ()) == [(1.506, 2.506)]


def _film(path: Path, sounds: list[tuple[float, float]], seconds: float) -> Path:
    time = np.arange(int(seconds * RATE)) / RATE
    heard = np.any([(time >= start) & (time < end) for start, end in sounds], axis=0)
    return _write(path, 0.3 * np.sin(2 * np.pi * 500 * time) * heard)


def _write(path: Path, samples: np.ndarray) -> Path:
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


def test_music_of_its_own_counts_only_while_it_is_heard(tmp_path: Path) -> None:
    """A clip from 2 to 14 s with music that pauses for 0.8 s and is silent for 3 s."""
    film = _film(tmp_path / "film.wav", [(2, 5), (5.8, 8), (11, 14)], 16)

    before, after = while_heard([(2, 14)], film, "", 16)

    assert astuple(before) == pytest.approx((2, 2, 8, 8), abs=0.05)
    assert astuple(after) == pytest.approx((11, 11, 14, 14), abs=0.05)


def test_music_that_fades_is_followed_from_its_full_level_to_nothing(tmp_path: Path) -> None:
    """A clip from 2 to 14 s whose sound fades out over 5-6 s and back in over 9-10 s."""
    time = np.arange(16 * RATE) / RATE
    level = np.interp(time, [2, 2, 5, 6, 9, 10, 14, 14], [0, 1, 1, 0, 0, 1, 1, 0], left=0, right=0)
    film = _write(tmp_path / "film.wav", 0.3 * np.sin(2 * np.pi * 500 * time) * level)

    before, after = while_heard([(2, 14)], film, "", 16)

    assert astuple(before) == pytest.approx((2, 2, 5, 6), abs=0.1)
    assert astuple(after) == pytest.approx((9, 10, 14, 14), abs=0.1)


def test_soft_music_is_still_heard(tmp_path: Path) -> None:
    film = _film(tmp_path / "film.wav", [(2, 14)], 16)
    soft = tmp_path / "soft.wav"
    subprocess.run(  # noqa: S603, S607 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(film), "-af", "volume=-35dB", str(soft)], check=True
    )

    (heard,) = while_heard([(2, 14)], soft, "", 16)

    assert astuple(heard) == pytest.approx((2, 2, 14, 14), abs=0.05)


def test_music_that_cannot_be_measured_counts_for_its_whole_clip(tmp_path: Path) -> None:
    broken = tmp_path / "film.mp4"
    broken.write_bytes(b"not a film")

    assert while_heard([(2, 5)], broken, "", 6) == [Heard(2, 2, 5, 5)]


def test_no_gaps_leave_the_sound_alone() -> None:
    assert gap_filter([]) == "anull"
