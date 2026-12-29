"""Sharp drum hits through every path to a finished film, heard as the listener's player does.

FFmpeg's AAC encoder can miss a sharp hit by almost its whole level. A finished film had one
drum hit at +0.9 dB true peak out of a mix that never passed -2 dB, and encoding that same mix
again gave anything from -4 to +4 dB there. So these listen to the finished file.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.film_sound_encode import encode_within_peak, loud_moments
from immich_memories.audio.mixer import DuckingConfig, MixConfig, mix_audio_with_ducking
from immich_memories.audio.mixer_helpers import (
    mix_audio_with_4stem_ducking,
    mix_audio_with_stem_ducking,
)
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.audio_mixer_service import AudioMixerService
from immich_memories.processing.streaming_audio import extract_and_mix_audio

pytestmark = pytest.mark.integration

RATE = 48000
SECONDS = 20
# ebur128 prints one decimal: -1.0 dB, and the rounding of a peak just under it.
CEILING_DB = -0.9


def _drums(seed: int) -> np.ndarray:
    """A hit every quarter second, thrown left and right, over two quiet tones."""
    rng = np.random.default_rng(seed)
    time = np.arange(RATE * SECONDS) / RATE
    tones = 0.12 * np.sin(2 * np.pi * 220 * time) + 0.08 * np.sin(2 * np.pi * 3300 * time)
    sound = np.repeat(tones[:, None], 2, axis=1)
    hit = np.arange(int(RATE * 0.12)) / RATE
    skin = np.sin(2 * np.pi * 180 * hit) * np.exp(-hit / 0.05)
    for index, at in enumerate(np.arange(0.25, SECONDS - 0.3, 0.25)):
        rattle = rng.normal(0, 0.5, (len(hit), 2)) * np.exp(-hit / 0.02)[:, None]
        start = int(at * RATE)
        sides = (1.0, 0.5) if index % 2 else (0.5, 1.0)
        sound[start : start + len(hit)] += (rattle + skin[:, None]) * sides
    return 1.2 * sound


def _write(path: Path, sound: np.ndarray) -> Path:
    raw = sound.astype("<f4").tobytes()
    command = ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "2"]
    subprocess.run([*command, "-i", "-", "-c:a", "pcm_f32le", str(path)], input=raw, check=True)
    return path


def _film(path: Path, sound: Path | None = None) -> Path:
    source = ["-i", str(sound)] if sound else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    picture = f"color=black:s=32x32:r=30:d={SECONDS}"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", picture, *source]
    codecs = ["-c:v", "libx264", "-c:a", "pcm_f32le", "-t", str(SECONDS)]
    subprocess.run([*command, *codecs, str(path)], check=True)
    return path


def _true_peak(path: Path) -> float:
    """The highest true peak in dB, measured by FFmpeg's loudness meter."""
    said = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn"]
        + ["-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    ).stderr
    return float(said.rsplit("Peak:", 1)[1].split()[0])


def _config() -> MixConfig:
    return MixConfig(
        ducking=DuckingConfig(music_volume_db=0.0, usual_volume_db=0.0),
        fade_in_seconds=0,
        fade_out_seconds=0,
    )


def _one_song(work: Path, drums: Path) -> Path:
    output = work / "out.mp4"
    mix_audio_with_ducking(_film(work / "film.mov"), drums, output, _config())
    return output


def _two_stems(work: Path, drums: Path) -> Path:
    # Three inputs are averaged there, so the drums come in three times as loud.
    loud, still = (
        _write(work / "loud.wav", 3 * _drums(2)),
        _write(work / "still.wav", 0 * _drums(2)),
    )
    output = work / "out.mp4"
    mix_audio_with_stem_ducking(_film(work / "film.mov"), still, loud, output, _config())
    return output


def _four_stems(work: Path, drums: Path) -> Path:
    still = _write(work / "still.wav", 0 * _drums(2))
    output = work / "out.mp4"
    film = _film(work / "film.mov")
    mix_audio_with_4stem_ducking(film, drums, still, still, still, output, _config())
    return output


def _simple_mix(work: Path, drums: Path) -> Path:
    loud = _write(work / "loud.wav", 2 * _drums(2))
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(), music_path=loud, music_volume=1.0
    )
    return AudioMixerService(settings)._add_music_simple(_film(work / "film.mov"), work / "out.mp4")


def _no_music(clips: int):
    def build(work: Path, drums: Path) -> Path:
        film = _film(work / "clip.mov", drums)
        output = work / "out.m4a"
        extract_and_mix_audio(
            [AssemblyClip(path=film, duration=float(SECONDS)) for _ in range(clips)],
            ["cut"] * (clips - 1),
            output,
            normalize_audio=False,
        )
        return output

    return build


@pytest.mark.parametrize(
    "build",
    [_one_song, _two_stems, _four_stems, _simple_mix, _no_music(1), _no_music(2)],
    ids=["song", "two-stems", "four-stems", "simple-mix", "one-clip", "two-clips"],
)
def test_no_path_to_a_film_lets_a_sharp_hit_through(tmp_path: Path, build) -> None:
    film = build(tmp_path, _write(tmp_path / "drums.wav", _drums(2)))

    # Both ends: the hits are in there at full level, and none of them comes out too loud.
    assert -4.0 < _true_peak(film) <= CEILING_DB


@pytest.mark.parametrize("seed", range(6))
def test_every_film_is_heard_and_corrected(tmp_path: Path, seed: int) -> None:
    film = _one_song(tmp_path, _write(tmp_path / "drums.wav", _drums(seed)))

    assert _true_peak(film) <= CEILING_DB


def test_only_the_loud_moment_is_turned_down(tmp_path: Path) -> None:
    time = np.arange(RATE * 4) / RATE
    quiet = np.repeat(0.3 * np.sin(2 * np.pi * 440 * time)[:, None], 2, axis=1)
    quiet[2 * RATE : 2 * RATE + 200] *= 3.3
    source, output = _write(tmp_path / "in.wav", quiet), tmp_path / "out.wav"
    rounds: list[str] = []

    def render(dip: str) -> None:
        rounds.append(dip)
        command = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-af", f"anull{dip}"]
        subprocess.run([*command, "-c:a", "pcm_f32le", str(output)], check=True)

    encode_within_peak(render, output, 4.0)

    raw = ["ffmpeg", "-v", "error", "-i", str(output), "-f", "f32le", "-"]
    heard = np.frombuffer(subprocess.run(raw, capture_output=True, check=True).stdout, "<f4")
    heard = heard.reshape(-1, 2)
    assert len(rounds) == 2 and rounds[0] == ""
    assert not loud_moments(output, 4.0)
    assert len(heard) == len(quiet)
    away = np.abs(time - 2.0) > 0.08
    np.testing.assert_allclose(heard[away], quiet[away], atol=1e-5)
    # Turned down as far as it has to be, not muted.
    assert 0.75 < np.abs(heard).max() < 10 ** (-1 / 20)
