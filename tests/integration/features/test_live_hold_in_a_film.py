"""A playing Live Photo between two videos, with a click track through the last shot."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.audio.song_loop import decode_stereo
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import click_track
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
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves one Live Photo between coloured videos"),
    pytest.mark.feature("live-photos.motion"),
]

_DAY = "2024-02-13"


def _picture(root, n, size, transfer):
    key = f"take-{n}"
    if n == 2:
        path = root / f"{key}.jpg"
        Image.new("RGB", size, (240, 40, 180)).save(path)
    else:
        colour = {0: (200, 80, 80), 1: (90, 160, 90), 3: (190, 170, 80), 4: (80, 140, 210)}[n]
        path = pan_video(root / f"{key}.mp4", "slow", size=size, hlg=transfer == HLG, colour=colour)
    return Picture(
        asset_id=key,
        filename=path.name,
        kind="still" if n == 2 else "video",
        taken_at=f"{_DAY}T1{n}:00:00.000Z",
        caption=key,
        scene=key,
        place=None,
        width=size[0],
        height=size[1],
        size=size,
        source_file=str(path),
        source_id=key,
        seconds=6,
        is_favorite=True,
    )


def _check_film(made, hold, clicks):
    lengths = [row["end_time"] - row["start_time"] for row in made.carriers]
    length = sum(lengths) + hold
    assert film_facts(made.film).duration == pytest.approx(length, abs=0.15)
    frames = frames_of(made.film, rate=30)
    # Only the Live Photo is grey. The next video is blue.
    chroma = np.median(frames[:, 32:64, 32:64, 1:], axis=(1, 2))
    grey = np.flatnonzero(np.max(np.abs(chroma - 512), axis=1) < 20)
    start, end = grey[0], grey[-1] + 1
    assert start / 30 == pytest.approx(lengths[0], abs=0.1)
    assert end / 30 == pytest.approx(sum(lengths[:2]) + hold, abs=0.1)
    assert chroma[end + 10, 0] > 600
    luma = frames[start:end, 32:64, 32:64, 0]
    change = np.abs(luma - luma[0]).mean(axis=(1, 2))
    assert np.flatnonzero(change > 35)[0] / 30 == pytest.approx(hold, abs=0.1)
    # The music still clicks on its own beat right through the following shots.
    sound = decode_stereo(made.film)
    assert len(sound) / 48000 == pytest.approx(length, abs=0.15)
    for at in clicks:
        if end / 30 < at < length - 2:
            samples = np.abs(sound[round((at - 0.1) * 48000) : round((at + 0.1) * 48000)])
            assert samples.max() > 5 * samples.mean()
            assert np.argmax(samples.max(axis=1)) / 48000 == pytest.approx(0.1, abs=0.04)


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_a_live_photo_holds_its_first_frame_then_plays_to_the_next_cut(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    size = (360, 640) if orientation == "portrait" else (640, 360)
    # The automatic length for five takes is 15 s. It fits the first, middle and last exactly.
    pictures = tuple(_picture(tmp_path, n, size, transfer) for n in range(5))
    chosen = ["take-0", "take-2", "take-4"]
    motion = tmp_path / "live.mp4"
    live_clip(motion, transfer)
    song = tmp_path / "clicks.wav"
    clicks = click_track(song, 120)
    args = (
        *("--start", _DAY, "--end", _DAY, "--orientation", orientation, "--transition", "cut"),
        *("--music", str(song), "--no-original-audio", "--quiet"),
    )
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false"}
    if transfer == HLG:
        env |= HDR_OUTPUT
    with library_with_held(
        tmp_path / "immich", fake_immich, pictures, {"take-2": motion}
    ) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args)
        assert [row["asset_id"] for row in made.carriers] == chosen
        live = made.carriers[1]
        assert live["kind"] == "live-motion" and live["speech_regions"] == []
        plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
        assert plan is not None
        [unit] = [unit for unit in plan.units if unit.effect == "live_hold"]
        assert unit.key == "take-2"
        hold = unit.seconds - (live["end_time"] - live["start_time"])
        assert 1.0 <= hold <= 1.4
        if transfer == HLG:
            assert_hdr(made.film, HLG)
        else:
            assert_standard(made.film)
        _check_film(made, hold, clicks)
        if transfer == STANDARD and orientation == "landscape":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [row["asset_id"] for row in plain.carriers] == chosen
            _check_film(plain, 0.0, clicks)
