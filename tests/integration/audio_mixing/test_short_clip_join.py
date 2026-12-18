"""Real-FFmpeg check that a short clip after a long one keeps the film's sound whole (#3114).

FFmpeg 7's command line feeds each input file from its own thread. A clip short
enough to be read whole before the long one is drained reaches end of file
first, and `acrossfade` then ends its output on the spot: a 10 s clip followed by
a 1 s clip came out 0.7-2 s long, every time, on the image's FFmpeg 7.1. FFmpeg 6
fed inputs only on demand and never showed it.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from immich_memories.audio.mixer import loop_audio_to_duration
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.streaming_audio import extract_and_mix_audio

# WHY: FFmpeg only — no ML model, so it is not pinned to the heavy audio_ml xdist group.
pytestmark = pytest.mark.integration

FPS = 30


def _tone(path: Path, seconds: float, hz: int) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f={hz}:r=48000:d={seconds}",
         "-ac", "2", "-c:a", "pcm_f32le", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _seconds(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return float(out)


@pytest.mark.parametrize("transition", ["fade", "long_fade"])
def test_a_short_clip_after_a_long_one_keeps_the_whole_sound(
    tmp_path: Path, transition: str
) -> None:
    long_wav = _tone(tmp_path / "long.wav", 10, 440)
    short_wav = _tone(tmp_path / "short.wav", 1, 660)
    clips = [AssemblyClip(tmp_path / "long.mp4", 10.0), AssemblyClip(tmp_path / "short.mp4", 1.0)]
    fade_frames = 9
    overlap = fade_frames / FPS * (2 if transition == "long_fade" else 1)

    # One run caught it every time on FFmpeg 7.1; a few more make a race that
    # only sometimes loses show up too.
    for run in range(5):
        out = tmp_path / f"mix_{run}.wav"
        extract_and_mix_audio(
            clips,
            [transition],
            out,
            fps=FPS,
            normalize_audio=False,
            pre_extracted_audio=[long_wav, short_wav],
            fade_frames=fade_frames,
        )
        assert _seconds(out) == pytest.approx(11.0 - overlap, abs=0.05), f"run {run}"


def test_a_short_track_loops_to_the_whole_length(tmp_path: Path) -> None:
    track = _tone(tmp_path / "track.wav", 1, 440)

    for run in range(5):
        looped = loop_audio_to_duration(
            track, 3.0, tmp_path / f"looped_{run}.mp3", crossfade_seconds=0.2
        )
        assert _seconds(looped) == pytest.approx(3.0, abs=0.06), f"run {run}"
