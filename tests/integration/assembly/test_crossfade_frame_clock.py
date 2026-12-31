"""Clip audio follows the frames actually blended, before final padding can hide drift."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.streaming_assembler import StreamingSettings, assemble_streaming
from immich_memories.processing.streaming_audio import extract_and_mix_audio, mux_video_audio
from tests.integration.conftest import ffprobe_json, requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]


def _sources(directory: Path, fps: float) -> list[Path]:
    paths = [directory / f"source-{index}.mkv" for index in range(2)]
    for index, path in enumerate(paths):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color={'red' if index else 'blue'}:size=64x64:rate={fps}:duration=1",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={440 + index * 440}:sample_rate=48000:duration=1",
                "-c:v",
                "ffv1",
                "-c:a",
                "pcm_s16le",
                str(path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
    return paths


@pytest.mark.parametrize(
    "fps, requested_fade, clip_count",
    [(fps, 0.25, count) for fps in (24, 25, 29.97, 30, 60) for count in (2, 75)] + [(30, 0.01, 2)],
)
def test_audio_overlap_uses_the_video_frame_clock(
    tmp_path: Path, fps: float, requested_fade: float, clip_count: int
) -> None:
    paths = _sources(tmp_path, fps)
    clips = [AssemblyClip(paths[index % 2], 1.0) for index in range(clip_count)]
    transitions = ["fade"] * (clip_count - 1)
    video, audio, film = (tmp_path / name for name in ("video.mp4", "audio.m4a", "film.mp4"))
    assemble_streaming(
        StreamingSettings(clips, transitions, video, 64, 64, fps, fade_duration=requested_fade)
    )
    extract_and_mix_audio(
        clips,
        transitions,
        audio,
        fade_duration=requested_fade,
        fps=fps,
        normalize_audio=False,
    )
    mux_video_audio(video, audio, film)
    streams = {stream["codec_type"]: stream for stream in ffprobe_json(film)["streams"]}
    audio_seconds = float(streams["audio"]["duration"])
    video_seconds = float(streams["video"]["duration"])
    expected_overlap = int(requested_fade * fps) / fps
    # MP4 records AAC's last packet duration in milliseconds; tolerate that mux rounding.
    source_seconds = clip_count * int(fps) / fps
    if clip_count == 2:
        assert source_seconds - audio_seconds == pytest.approx(expected_overlap, abs=0.001)
    expected_seconds = source_seconds - (clip_count - 1) * expected_overlap
    assert video_seconds == pytest.approx(expected_seconds, abs=0.001)
    assert audio_seconds == pytest.approx(video_seconds, abs=1 / fps)


def _frame_at(film: Path, index: int) -> list[int]:
    """The RGB of the centre pixel of frame `index`."""
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(film),
            "-vf",
            f"select=eq(n\\,{index}),crop=2:2:32:32",
            "-fps_mode",
            "passthrough",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout
    return list(raw[:3])


@pytest.mark.parametrize(
    "joins, overlap_frames",
    [
        (["cut", "cut"], 0),
        (["fade", "fade"], 2 * 6),
        (["long_fade", "fade"], 12 + 6),
        (["dip", "dip"], 0),
        (["long_fade", "dip"], 12),
    ],
)
def test_every_join_keeps_sound_and_picture_the_same_length(
    tmp_path: Path, joins: list[str], overlap_frames: int
) -> None:
    fps = 30
    paths = _sources(tmp_path, fps)
    clips = [AssemblyClip(paths[index % 2], 1.0) for index in range(3)]
    video, audio, film = (tmp_path / name for name in ("video.mp4", "audio.m4a", "film.mp4"))
    assemble_streaming(StreamingSettings(clips, joins, video, 64, 64, fps, fade_duration=0.2))
    extract_and_mix_audio(clips, joins, audio, fade_duration=0.2, fps=fps, normalize_audio=False)
    mux_video_audio(video, audio, film)
    streams = {stream["codec_type"]: stream for stream in ffprobe_json(film)["streams"]}
    video_seconds = float(streams["video"]["duration"])

    # A long fade overlaps twice a fade's 6 frames; a dip overlaps nothing.
    assert video_seconds == pytest.approx((3 * fps - overlap_frames) / fps, abs=0.001)
    assert float(streams["audio"]["duration"]) == pytest.approx(video_seconds, abs=1 / fps)


@pytest.mark.parametrize("color, level", [("white", 255), ("black", 0)])
def test_a_dip_reaches_the_fade_colour_between_its_clips(
    tmp_path: Path, color: str, level: int
) -> None:
    fps = 30
    blue, red = _sources(tmp_path, fps)
    clips = [AssemblyClip(blue, 1.0), AssemblyClip(red, 1.0)]
    film = tmp_path / "video.mp4"
    assemble_streaming(
        StreamingSettings(clips, ["dip"], film, 64, 64, fps, fade_duration=0.2, dip_color=color)
    )

    # The blue clip's last frame is the colour itself; the red one climbs out of it.
    bottom = _frame_at(film, fps - 1)
    assert all(abs(value - level) <= 12 for value in bottom), bottom
    assert _frame_at(film, fps - 7)[2] > 150  # still blue before the dip
    assert _frame_at(film, fps + 6)[0] > 150  # red once it is out
