"""A copied cut plays its window, not the GOP before it, and its sound stays on its picture (#3153).

A stream copy can only start on a keyframe. The frames between that keyframe and the window's
start come along; the container has to hide them, or the film plays up to a GOP early. The
source here numbers every frame in two grey bars and clicks on every whole second, so the film
says which source frame it shows and when each second's sound arrives.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.config import Config
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.clips import extract_clip
from immich_memories.processing.video_assembler import VideoAssembler
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

FPS = 30
SIZE = (320, 180)
GOP_SECONDS = 2
SAMPLE_RATE = 48000
FRAME = 1 / FPS

# Two bars: the left one counts frames modulo 16, the right one sixteens: 256 distinct frames.
_NUMBERED = (
    f"color=black:s={SIZE[0]}x{SIZE[1]}:r={FPS}:d=8,format=yuv420p,"
    "geq=lum='if(lt(X,W/2),mod(N,16)*16+8,floor(N/16)*16+8)':cb=128:cr=128"
)
_CLICKS = f"aevalsrc='if(lt(mod(t,1),0.005),0.9,0)':s={SAMPLE_RATE}:d=8"

# Phone footage: H.264 with B-frames in an MP4, HEVC with B-frames in a QuickTime file.
_CODECS = {
    "h264": ("libx264", ".mp4", ["-bf", "2", "-x264-params", "scenecut=0"]),
    "hevc": (
        "libx265",
        ".MOV",
        ["-tag:v", "hvc1", "-x265-params", "bframes=3:scenecut=0:log-level=error"],
    ),
}


def _has_encoder(name: str) -> bool:
    listed = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=False
    ).stdout
    return f" {name} " in listed


def _source(directory: Path, codec: str) -> Path:
    encoder, suffix, extra = _CODECS[codec]
    if not _has_encoder(encoder):
        pytest.skip(f"FFmpeg has no {encoder}")
    source = directory / f"phone{suffix}"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", _NUMBERED, "-f", "lavfi", "-i", _CLICKS,
            "-c:v", encoder, "-g", str(GOP_SECONDS * FPS), "-keyint_min", str(GOP_SECONDS * FPS),
            *extra, "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-shortest", str(source),
        ],
        check=True,
    )  # fmt: skip
    return source


def _bars(video: Path) -> np.ndarray:
    """Each decoded frame's two bar levels, in decoding order."""
    width, height = SIZE
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(video), "-map", "0:v:0", "-fps_mode", "passthrough",
            "-vf", f"scale={width}:{height}", "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width).astype(float)
    rows = frames[:, height // 4 : 3 * height // 4]
    low = rows[:, :, width // 8 : 3 * width // 8].mean(axis=(1, 2))
    high = rows[:, :, 5 * width // 8 : 7 * width // 8].mean(axis=(1, 2))
    return np.stack([low, high], axis=1)


def _frame_numbers(film: Path, source: Path) -> list[int]:
    """The source frame each decoded frame of `film` shows.

    Matched against the source's own decoded bars, so an encoder that shifts grey
    levels (VideoToolbox does) reads the same as one that keeps them.
    """
    numbered = _bars(source)
    return [int(np.abs(numbered - bars).sum(axis=1).argmin()) for bars in _bars(film)]


def _click_times(film: Path) -> list[float]:
    """Seconds into the film's sound at which each click starts."""
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(film), "-map", "0:a:0",
            "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    sound = np.abs(np.frombuffer(raw, dtype=np.float32))
    # Loudness normalisation scales the clicks; they still stand far above the silence.
    loud = np.flatnonzero(sound > sound.max() / 3)
    starts = [int(i) for k, i in enumerate(loud) if k == 0 or i - loud[k - 1] > SAMPLE_RATE // 10]
    return [start / SAMPLE_RATE for start in starts]


def _film(tmp_path: Path, source: Path, windows: list[tuple[float, float]]) -> Path:
    config = Config()
    clips = [
        AssemblyClip(
            path=extract_clip(
                source, start, end, output_path=tmp_path / f"cut{i}{source.suffix}", config=config
            ),
            duration=end - start,
        )
        for i, (start, end) in enumerate(windows)
    ]
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(12),
        target_resolution=SIZE,
        transition=TransitionType.CUT,
        scale_mode="fit",
    )
    return VideoAssembler(settings).assemble(clips, tmp_path / "film.mp4")


@pytest.mark.parametrize("codec", ["h264", "hevc"])
def test_a_film_of_copied_cuts_plays_each_window_from_its_first_frame(tmp_path, codec):
    source = _source(tmp_path, codec)
    # Both windows start mid-GOP: the keyframes before them are at 2 s and 6 s.
    windows = [(2.5, 4.5), (6.3, 7.5)]

    film = _film(tmp_path, source, windows)

    shown = _frame_numbers(film, source)
    film_fps = len(shown) / sum(end - start for start, end in windows)
    first_of_second = round((windows[0][1] - windows[0][0]) * film_fps)
    played = {
        "first window starts": shown[0] / FPS,
        "first window ends": shown[first_of_second - 1] / FPS,
        "second window starts": shown[first_of_second] / FPS,
        "second window ends": shown[-1] / FPS,
    }
    planned = {
        "first window starts": windows[0][0],
        "first window ends": windows[0][1] - 1 / film_fps,
        "second window starts": windows[1][0],
        "second window ends": windows[1][1] - 1 / film_fps,
    }
    for moment, at in planned.items():
        assert played[moment] == pytest.approx(at, abs=FRAME + 1e-6), moment


@pytest.mark.parametrize("codec", ["h264", "hevc"])
@pytest.mark.parametrize(
    "window",
    [(2.5, 4.5), (4.0, 6.0)],
    ids=["mid-gop", "on-a-keyframe"],
)
def test_a_copied_cut_s_sound_stays_on_its_picture(tmp_path, codec, window):
    source = _source(tmp_path, codec)
    start, end = window
    # A second clip makes this the film's real route: every clip decoded, its sound mixed.
    film = _film(tmp_path, source, [window, (6.3, 7.5)])

    shown = _frame_numbers(film, source)
    film_fps = len(shown) / ((end - start) + 1.2)
    clicks = [t for t in _click_times(film) if 0.1 < t < end - start - 0.1]
    assert clicks, "the window holds whole seconds, so its sound must click"
    for click in clicks:
        # The click of source second s belongs with the frame that shows s * FPS.
        second = round(shown[round(click * film_fps)] / FPS)
        picture = shown.index(second * FPS) / film_fps
        assert click == pytest.approx(picture, abs=FRAME), f"second {second}: heard {click:.3f}"


@pytest.mark.parametrize("codec", ["h264", "hevc"])
def test_a_one_clip_film_s_sound_has_no_hole(tmp_path, codec):
    source = _source(tmp_path, codec)
    window = (2.5, 4.5)

    film = _film(tmp_path, source, [window])

    starts = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(film),
        ],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    packets = [tuple(float(value) for value in line.split(",")[:2]) for line in starts]
    holes = [
        (end, following)
        for (start, length), (following, _) in zip(packets, packets[1:], strict=False)
        if following - (end := start + length) > 0.001
    ]
    assert holes == []
    shown = _frame_numbers(film, source)
    film_fps = len(shown) / (window[1] - window[0])
    for click in [t for t in _click_times(film) if t > 0.1]:
        second = round(shown[round(click * film_fps)] / FPS)
        picture = shown.index(second * FPS) / film_fps
        assert click == pytest.approx(picture, abs=FRAME), f"second {second}: heard {click:.3f}"
