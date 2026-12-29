"""The speed ramp as a unit of a film: where it plays from, how long, and what is heard."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.units import SHOT, Picture, Unit
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import Studio, UnitToDraw
from immich_memories.generate_speed_ramp import draw_speed_ramp, own_sound
from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.speed_ramp import SPEED_RAMP

_PLAN = EncodingPlan(
    codec=OutputCodec.H264,
    encoder="libx264",
    encoder_args=("-c:v", "libx264"),
    target_transfer=HdrTransfer.NONE,
    tone_map_to_sdr=False,
    pixel_format="yuv420p",
    container="mp4",
)
# In seconds of the video the clip was cut from, 10 seconds into it.
KEYS = [
    [11.3, 1.0], [11.5, 1.0], [11.75, 2.4], [12.75, 2.4], [13.0, 0.38], [13.55, 0.38], [13.8, 1.0]
]  # fmt: skip


def _clip(folder: Path, *, sound: bool = True) -> AssemblyClip:
    """Six seconds from 9 s to 15 s of a video, of which the film plays 10 s to 14.5 s."""
    path = folder / "source.mp4"
    tone = ["-f", "lavfi", "-i", "sine=440:r=48000:d=6"] if sound else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6", *tone]
        + ["-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return AssemblyClip(
        path, 4.5, asset_id="a", input_seek=1.0, head_reach=1.0, tail_reach=0.5, has_music=True
    )


def _drawn(
    folder: Path, seconds: float = 4.0, *, sound: bool = True, keys: list | None = None
) -> AssemblyClip:
    options = {"keys": keys or KEYS, "opens": 10.0}
    unit = Unit(SHOT, (Picture("a"),), effect=SPEED_RAMP, options=options)
    params = GenerationParams([], folder / "film.mp4", Config(), photo_fps=30)
    studio = Studio(
        params, AssemblySettings(encoding_plan=_PLAN, target_resolution=(320, 180)), folder, {}
    )
    return draw_speed_ramp(
        UnitToDraw(unit, seconds, (None,), None), [_clip(folder, sound=sound)], studio
    )


def _loudness(path: Path) -> np.ndarray:
    """The level of the sound in every thirtieth of a second, each at the time it plays."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-af", "aresample=async=1:first_pts=0"]
        + ["-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
        check=True,
        capture_output=True,
    ).stdout
    samples = np.frombuffer(raw, np.float32)
    return np.abs(samples[: len(samples) // 1600 * 1600].reshape(-1, 1600)).max(1)


def _sound_seconds(path: Path) -> float:
    asked = ["-select_streams", "a:0", "-show_entries", "stream=duration", "-of", "csv=p=0"]
    said = subprocess.run(
        ["ffprobe", "-v", "error", *asked, str(path)], check=True, capture_output=True, text=True
    )
    return float(said.stdout)


def test_it_lasts_as_long_as_it_was_asked_to(tmp_path):
    drawn = _drawn(tmp_path)

    assert drawn.duration == pytest.approx(4.0, abs=0.04)
    assert drawn.has_music
    # What lies behind its end stays there for the ending or a card to play on into.
    assert ProbeCache().get(drawn.path).duration_seconds > drawn.duration + 0.3


def test_its_own_sound_is_heard_only_at_normal_speed(tmp_path):
    heard = _loudness(_drawn(tmp_path).path) > 0.02

    # Two thirds of a second at normal speed, the ramp for 2.6 seconds, and normal again.
    assert heard[:15].all()
    assert not heard[24:98].any()
    assert heard[-10:].all()


def test_a_sound_that_only_starts_after_the_ramp_is_heard_there(tmp_path):
    fast_from_the_start = [[10.0, 2.4], [11.5, 2.4], [11.75, 0.38], [12.3, 0.38], [12.55, 1.0]]

    drawn = _drawn(tmp_path, keys=fast_from_the_start).path

    heard = _loudness(drawn) > 0.02
    assert not heard[:30].any()
    assert heard[-10:].all()
    # A player goes by the times written in the file.
    assert _sound_seconds(drawn) == pytest.approx(len(heard) / 30, abs=0.1)


def test_a_silent_video_stays_silent(tmp_path):
    assert not ProbeCache().get(_drawn(tmp_path, sound=False).path).has_audio


def test_a_short_stretch_at_normal_speed_says_nothing():
    speeds = [1.0] * 25 + [2.4] * 10 + [1.0] * 8 + [0.4] * 10 + [1.0] * 30

    assert own_sound(np.array(speeds), 30) == [(0, 25), (53, 83)]


def test_without_room_for_the_ramp_it_is_not_drawn(tmp_path):
    with pytest.raises(ValueError, match="fit"):
        _drawn(tmp_path, seconds=1.5)
