"""A video that runs up fast and slows down where something happens."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.speed_ramp import draw_ramp, fitted_keys, ramp_seconds, ramp_times

# Runs up from 0.5 s, and is slow from 2.0 s on, where something happens.
KEYS = ((0.3, 1.0), (0.5, 1.0), (0.75, 2.4), (1.75, 2.4), (2.0, 0.38), (2.55, 0.38), (2.8, 1.0))


def test_the_speed_eases_from_one_key_to_the_next():
    at, speed = ramp_times(KEYS, 30)

    assert at[0] == pytest.approx(0.3)
    assert speed[0] == pytest.approx(1.0)
    assert speed.max() == pytest.approx(2.4, abs=0.01)
    assert speed.min() == pytest.approx(0.38, abs=0.01)
    # A step from one speed to the next would jump by 2 in a frame.
    assert np.abs(np.diff(np.log(speed))).max() < 0.75
    assert (np.diff(at) > 0).all()


def test_each_frame_moves_the_source_on_by_its_own_speed():
    at, speed = ramp_times(KEYS, 30)

    assert np.diff(at) == pytest.approx((speed[:-1] + speed[1:]) / 2 / 30, abs=0.006)


@pytest.mark.parametrize("seconds", [3.1, 3.4, 3.8])
def test_normal_speed_around_it_fills_the_time_it_is_given(seconds):
    keys = fitted_keys(KEYS, seconds, 0.0, 6.0, 30)

    assert keys is not None
    assert len(ramp_times(keys, 30)[0]) == pytest.approx(seconds * 30, abs=2)
    assert [key for key in keys if key in KEYS] == list(KEYS)
    assert keys[0][0] >= 0


def test_it_stays_inside_the_footage_there_is():
    keys = fitted_keys(KEYS, 3.3, 0.1, 3.0, 30)

    assert keys is not None
    assert keys[0][0] >= 0.1
    assert keys[-1][0] <= 3.0


def test_with_too_little_footage_it_is_shorter_than_asked():
    keys = fitted_keys(KEYS, 6.0, 0.1, 3.0, 30)

    assert keys is not None
    assert (keys[0][0], keys[-1][0]) == (pytest.approx(0.1), 3.0)
    assert ramp_seconds(keys, 30) < 4.0


@pytest.mark.parametrize(("seconds", "last"), [(1.0, 6.0), (5.0, 2.7)])
def test_without_the_time_or_the_footage_there_is_no_ramp(seconds, last):
    assert fitted_keys(KEYS, seconds, 0.0, last, 30) is None


def _bar(folder: Path, form: str = "yuv420p", colour: str = "") -> Path:
    """A bar that crosses a grey picture at a steady 120 pixels a second."""
    clip = folder / f"bar-{form}.mp4"
    moving = (
        f"color=gray:s=480x270:r=60:d=4,format={form}[b];"
        f"color=white:s=40x150:r=60:d=4,format={form}[w];[b][w]overlay=x='120*t':y=60:format=auto{colour}"
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", moving, "-c:v", "libx264", "-crf"]
        + ["12", "-pix_fmt", form, str(clip)],
        check=True,
    )
    return clip


def _frames(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 270, 480)


def _middles(frames: np.ndarray) -> np.ndarray:
    """Where the bar is in each frame."""
    row = np.clip(frames[:, 135].astype(float) - 140, 0, None)
    return (row * np.arange(480)).sum(1) / row.sum(1)


def test_the_picture_goes_fast_then_slow_without_standing_still(tmp_path):
    drawn = tmp_path / "ramp.mkv"
    draw_ramp(_bar(tmp_path), KEYS, drawn, fps=30)

    at, _ = ramp_times(KEYS, 30)
    middles = _middles(_frames(drawn))

    assert len(middles) == len(at)
    assert np.median(np.abs(middles - (120 * at + 20))) < 1
    # Slow motion shows a new picture in every frame, not the same one twice.
    slow = np.diff(middles[(at > 2.05) & (at < 2.5)])
    assert np.median(slow) == pytest.approx(120 * 0.38 / 30, abs=0.1)
    assert slow.min() > 0.5


def test_only_the_fast_part_is_blurred(tmp_path):
    drawn = tmp_path / "ramp.mkv"
    draw_ramp(_bar(tmp_path), KEYS, drawn, fps=30)

    at, speed = ramp_times(KEYS, 30)
    frames = _frames(drawn).astype(int)[:, 135]
    edges = ((frames > 145) & (frames < 215)).sum(1)

    assert edges[speed > 2.3].min() >= 4
    assert edges[speed < 0.5].max() <= 3


def test_an_hdr_video_stays_hdr(tmp_path):
    hlg = ",setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=arib-std-b67"
    drawn = tmp_path / "ramp.mkv"
    draw_ramp(_bar(tmp_path, "yuv420p10le", hlg), KEYS, drawn, fps=30)

    found = ProbeCache().get(drawn)
    assert found.pixel_format == "yuv420p10le"
    assert found.color_transfer == "arib-std-b67"
