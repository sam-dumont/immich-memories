"""The last still can be worth keeping and too dark to hold through the fade."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.title_background_renderer import TitleBackgroundRenderer
from tests.integration.conftest import requires_ffmpeg

pytestmark = requires_ffmpeg

SIZE = (240, 160)
FPS = 20


def _photo(folder: Path, name: str, grey: int, *, lit_subject: bool = False) -> AssemblyClip:
    path = folder / f"{name}.mp4"
    source = (
        f"color=0x{grey:02x}{grey:02x}{grey:02x}:size={SIZE[0]}x{SIZE[1]}:rate={FPS}:duration=3"
    )
    if lit_subject:
        source += ",drawbox=x=80:y=40:w=80:h=80:color=0x808080:t=fill"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, str(path)],
        check=True,
        timeout=30,
    )
    return AssemblyClip(path, 3.0, asset_id=name, is_photo=True)


def _levels(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=2:2",
         "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
        check=True, capture_output=True, timeout=30,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(-1, 4).mean(axis=1)


def _ending(folder: Path, shots: list[AssemblyClip], seconds: float = 1.0) -> np.ndarray:
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        title_screens=TitleScreenSettings(fade_color="blur"),
    )
    renderer = TitleBackgroundRenderer(settings, FFmpegProber(settings))
    tail = renderer.render_last_clip(shots, folder, *SIZE, FPS, None, seconds=seconds)
    assert tail is not None
    return _levels(tail)


@pytest.mark.parametrize("seconds", [1.0, 0.0])
def test_the_ending_plays_the_dark_photo_then_returns_to_the_clear_picture(tmp_path, seconds):
    shots = [_photo(tmp_path, "day", 130), _photo(tmp_path, "night", 10)]
    levels = _ending(tmp_path, shots, seconds)
    assert levels[0] < 20
    assert levels[-1] > 110
    assert np.abs(np.diff(levels)).max() < 30


def test_a_night_film_does_not_reach_back_to_daylight(tmp_path):
    night = _photo(tmp_path, "night", 10)
    shots = [_photo(tmp_path, "day", 160), night, night, night, night]
    levels = _ending(tmp_path, shots)
    assert len(levels) == FPS
    assert levels.max() < 20


def test_a_lit_subject_keeps_the_ending_even_in_a_mostly_dark_scene(tmp_path):
    shots = [_photo(tmp_path, "day", 130), _photo(tmp_path, "night", 8, lit_subject=True)]
    assert _ending(tmp_path, shots).max() < 50


def test_a_video_ending_in_black_keeps_its_own_fade(tmp_path):
    video = _photo(tmp_path, "video", 8)
    video.is_photo = False
    assert _ending(tmp_path, [_photo(tmp_path, "day", 130), video]).max() < 20


def test_the_nearest_clear_picture_can_be_two_shots_back(tmp_path):
    shots = [
        _photo(tmp_path, "day", 160),
        _photo(tmp_path, "dusk", 90),
        _photo(tmp_path, "dark", 15),
        _photo(tmp_path, "night", 10),
    ]
    assert _ending(tmp_path, shots)[-1] == pytest.approx(90, abs=5)
