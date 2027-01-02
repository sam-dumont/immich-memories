"""A blue video draws back into the last wall. The other tiles play silently."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.audio.song_loop import decode_stereo
from tests.e2e.fake_library import Picture
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
    live_clip,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.integration.features.test_speed_ramp import _tone
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves nine takes, including one Live Photo"),
    pytest.mark.feature("photos.groups"),
]

_DAY = datetime(2031, 2, 1, 8, tzinfo=UTC)
_SIZES = {"portrait": (360, 640), "landscape": (640, 360), "square": (480, 480)}


def _library(root, size, hlg):
    rng = np.random.default_rng(42)
    for n in range(9):
        key = f"take-{n}"
        if n in {0, 8}:
            path = root / f"{key}.mp4"
            colour = (60, 75, 190) if n else (190, 60, 60)
            video = pan_video(root / f"{key}-pan.mp4", "left", size=size, hlg=hlg, colour=colour)
            sound = f"sine=f={2000 if n else 1600}:r=48000:d=6"
            inputs = ["ffmpeg", "-v", "error", "-i", video, "-f", "lavfi", "-i", sound]
            subprocess.run([*inputs, "-c:v", "copy", "-c:a", "aac", path], check=True)
        else:
            path = root / f"{key}.jpg"
            grain = rng.integers(30, 180, (60, 60, 1), dtype=np.uint8)
            image = grain + np.array([0, 70, 0], np.uint8)
            Image.fromarray(image).resize(size, Image.Resampling.NEAREST).save(path)
        yield Picture(
            key,
            path.name,
            "video" if n in {0, 8} else "still",
            (_DAY + timedelta(hours=n)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=size[0],
            height=size[1],
            source_id=key,
            source_file=str(path),
            seconds=6,
            is_favorite=True,
        )


def _last_shot(made):
    times = json.loads((made.film.parent / "run_metadata.json").read_text())["shot_times"]
    start, seconds = times["take-8"]
    return frames_of(made.film, start, seconds, rate=10), start, seconds


def _moving_tiles(frames):
    # Once the wall has settled, motion inside each tile can only come from playback.
    settled = frames[-15:-5]
    cb, cr = np.median(settled[..., 1:], axis=0).transpose(2, 0, 1)
    grey = (abs(cb - 512) < 15) & (abs(cr - 512) < 15)
    for colour in (cb > 610, cr > 610, grey):
        # The thin gaps between tiles have the blue video's blurred colour.
        tile = cv2.erode(colour.astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
        assert 0.03 < tile.mean() < 0.25
        assert np.ptp(settled[..., 0], axis=0)[tile].mean() > 40


@pytest.mark.parametrize("orientation", _SIZES)
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_last_video_draws_back_into_playing_tiles(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    pictures = tuple(_library(tmp_path, _SIZES[orientation], transfer == HLG))
    motion = tmp_path / "live.mp4"
    live_clip(motion, transfer)
    soundtrack = _tone(tmp_path / "tone.wav", 800, 50)
    args = (
        *("--memory-type", "special_day", "--day", _DAY.date().isoformat(), "--include-photos"),
        *("--duration", "45", "--orientation", orientation, "--transition", "cut"),
        *("--music", str(soundtrack), "--quiet"),
    )
    env = outbound_trap.env()
    if transfer == HLG:
        env |= HDR_OUTPUT
    with library_with_held(
        tmp_path / "immich", fake_immich, pictures, {"take-4": motion}
    ) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args)
        shots = [r["asset_id"] for r in made.carriers]
        assert shots == [p.asset_id for p in pictures]
        assert made.carriers[4]["kind"] == "live-motion"
        plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
        assert plan is not None
        [wall] = [u for u in plan.units if u.effect == "wall" and u.key == "take-8"]
        assert set(wall.extra) == set(shots[:-1])
        if transfer == STANDARD and orientation == "landscape":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in plain.carriers] == shots
            assert (_last_shot(plain)[0][-10, ..., 1] > 610).mean() > 0.9
    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    frames, start, seconds = _last_shot(made)
    assert (frames[3, ..., 1] > 610).mean() > 0.9
    _moving_tiles(frames)
    # Keep the soundtrack and final video. Leave the red tile's 1.6 kHz tone out.
    sample = round((start + seconds - 1.5) * 48000)
    sound = decode_stereo(made.film)[sample : sample + 48000, 0]
    spectrum = np.abs(np.fft.rfft(sound))
    assert min(spectrum[800], spectrum[2000]) > 100 * max(spectrum[1600], 0.001)
