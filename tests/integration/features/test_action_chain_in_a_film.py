"""Listen for three different clicks from three videos on the finished film."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from functools import partial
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
    colour_of,
    frame_at,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.integration.features.scripted_preparation import run_prepared
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves three videos with clicks beside the film's photos"),
    pytest.mark.feature("music.own-track"),
]

_DAY = datetime(2031, 1, 1, 8, tzinfo=UTC)
_TAPS = ((190, 60, 60), (60, 190, 80), (80, 60, 195))

# WHY: these are the first films this library makes. Supply the sound readings a previous
# cut would have banked. The search, selection, planning and rendering are the app's.
_BANK = """
from immich_memories.analysis.structure import extra_pictures
def windows(store, digests, producer):
    bins = [[i / 2, -10 if i == 6 else -50] for i in range(12)]
    return {key: dict(loudness=bins, heard=[0, 6], speech=[], activity=[]) for key in digests}
extra_pictures.banked_motion_residuals = windows
"""


def _library(root, hlg):
    size = (640, 360)
    rng = np.random.default_rng(42)
    for n in range(11):
        key = f"take-{n}"
        tap = 4 <= n <= 6
        if tap:
            path = root / f"{key}.mp4"
            silent = pan_video(
                root / f"{key}-pan.mp4", "slow", size=size, hlg=hlg, colour=_TAPS[n - 4]
            )
            # A 30 ms click at second three, its pitch unique to the take.
            sound = f"sine=f={n * 400}:r=48000:d=0.03,adelay=3000,apad=whole_dur=6"
            video = ["ffmpeg", "-v", "error", "-i", silent, "-f", "lavfi", "-i", sound]
            subprocess.run([*video, "-c:v", "copy", "-c:a", "aac", path], check=True)
        elif n == 10:
            # The film takes its colour transfer from a video of the cut.
            path = pan_video(root / f"{key}.mp4", "slow", size=size, hlg=hlg)
        else:
            path = root / f"{key}.jpg"
            grain = rng.integers(30, 220, (60, 60), dtype=np.uint8)
            Image.fromarray(grain).resize(size, Image.Resampling.NEAREST).convert("RGB").save(path)
        yield Picture(
            key,
            path.name,
            "video" if tap or n == 10 else "still",
            (_DAY + timedelta(minutes=30 * n)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=size[0],
            height=size[1],
            source_id=key,
            source_file=str(path),
            seconds=6,
            is_favorite=not tap,
        )


def _taps(path):
    # Read each pitch in 10 ms slices. The song's clicks are noise, with no one pitch.
    sound = decode_stereo(path)[:, 0]
    samples = sound[: len(sound) // 480 * 480].reshape(-1, 480)
    spectrum = np.abs(np.fft.rfft(samples, axis=1))
    return spectrum[:, [16, 20, 24]] / np.maximum(spectrum.mean(axis=1, keepdims=True), 1e-4)


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_three_video_clicks_land_two_beats_apart(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    # Keep one library for both shapes. The portrait render has to fit the wide videos.
    pictures = tuple(_library(tmp_path, transfer == HLG))
    song = tmp_path / "clicks.wav"
    bpm = 120 if orientation == "landscape" else 100
    beats = np.array(click_track(song, bpm))
    day = _DAY.date().isoformat()
    args = (
        *("--memory-type", "special_day", "--day", day, "--include-photos", "--duration", "24"),
        *("--orientation", orientation, "--transition", "cut", "--music", str(song), "--quiet"),
    )
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false"}
    if transfer == HLG:
        env |= HDR_OUTPUT
    runner = partial(run_prepared, before=_BANK)
    with library_with_held(tmp_path / "immich", fake_immich, pictures) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args, runner=runner)
        assert [row["asset_id"] for row in made.plan["group_material"]["videos"]] == [
            "take-4",
            "take-5",
            "take-6",
        ]
        plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
        assert plan is not None
        [unit] = [u for u in plan.units if u.effect == "chain"]
        if transfer == STANDARD and orientation == "landscape":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args, runner=runner)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in made.carriers] == [r["asset_id"] for r in plain.carriers]
            assert _taps(plain.film).max() < 15
    facts = film_facts(made.film)
    assert facts.duration <= 24
    assert (facts.width < facts.height) == (orientation == "portrait")
    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    record = json.loads((made.film.parent / "run_metadata.json").read_text())
    before, after = unit.beside
    start = sum(record["shot_times"][before])
    end = record["shot_times"][after][0]
    first = np.argmin(np.abs(beats - start))
    assert start == pytest.approx(beats[first], abs=0.08)
    assert end == pytest.approx(beats[first + 6], abs=0.08)
    pitches = _taps(made.film)
    assert pitches.max(axis=0).min() > 15
    assert pitches.argmax(axis=0) / 100 == pytest.approx(beats[first : first + 6 : 2], abs=0.08)
    colours = [colour_of(frame_at(made.film, beat)) for beat in beats[first + 1 : first + 6 : 2]]
    assert colours[0][2] > 600 and colours[1][1] < 470 and colours[2][1] > 600
