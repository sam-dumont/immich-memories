"""Time the shots in the finished film, including the pass that cuts to the music."""

from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.e2e.fake_library import CAST, Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import click_track
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
)
from tests.integration.features.real_editor import (
    _REAL_EDITOR,
    generate,
    home_on,
    library_with_held,
    run,
)
from tests.integration.features.scripted_preparation import NO_GROUPS
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves alternating blue and red shots on one day"),
    pytest.mark.feature("photos.pace"),
]


def _library(root, size, hlg):
    start = datetime(2032, 1, 1, 7, tzinfo=UTC)
    rng = np.random.default_rng(42)
    # Four gaps of 22 minutes among gaps of an hour. Each still gets its own moment.
    minutes = (0, 60, 120, 180, 240, 262, 284, 306, 328, 388, 448, 508)
    for n, minute in enumerate(minutes):
        key = f"picture-{n}"
        colour = (170, 70, 65) if n % 2 else (65, 75, 170)
        if n == 2:
            # One selected video sets the transfer of the finished film.
            path = pan_video(root / f"{key}.mp4", "slow", size=size, hlg=hlg, colour=colour)
        else:
            path = root / f"{key}.jpg"
            grain = rng.integers(-55, 55, (48, 48, 1))
            pixels = (grain + colour).astype(np.uint8)
            Image.fromarray(pixels).resize(size, Image.Resampling.NEAREST).save(path)
        yield Picture(
            key,
            path.name,
            "video" if n == 2 else "still",
            (start + timedelta(minutes=minute)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=size[0],
            height=size[1],
            source_id=key,
            source_file=str(path),
            seconds=6,
            people=CAST[:1],
            is_favorite=n % 2 == 0,
        )


def _holds(made, pictures, beats):
    assert [row["asset_id"] for row in made.carriers] == [p.asset_id for p in pictures]
    facts = film_facts(made.film)
    frames = frames_of(made.film, size=(24, 24))
    cb, cr = frames[:, 6:-6, 6:-6, 1:].mean(axis=(1, 2)).T
    blue = cb > cr
    changes = np.flatnonzero(np.diff(blue)) + 1
    assert blue[0] and len(changes) == len(pictures) - 1
    # Only the video can lack spare frames to reach a beat.
    for cut in np.delete(changes, 2) / facts.fps:
        assert min(abs(beats - cut)) < 0.08
    return np.diff([0, *changes, len(frames)]) / facts.fps


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_the_film_quickens_then_settles_on_the_beat(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    size = (640, 360) if orientation == "landscape" else (360, 640)
    pictures = tuple(_library(tmp_path, size, transfer == HLG))
    song = tmp_path / "clicks.wav"
    beats = np.array(click_track(song, 120))
    args = (
        *("--memory-type", "special_day", "--day", pictures[0].day, "--include-photos"),
        *("--duration", "60", "--orientation", orientation, "--transition", "smart"),
        *("--music", str(song), "--quiet"),
    )
    # Keep each photo on its own screen so its colour measures its length to the frame.
    env = outbound_trap.env() | {
        "IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false",
        "IMMICH_MEMORIES_DEFAULTS__TRANSITION_DURATION": "0",
    }
    if transfer == HLG:
        env |= HDR_OUTPUT
    with library_with_held(tmp_path / "immich", fake_immich, pictures) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args, runner=partial(run, child=NO_GROUPS + _REAL_EDITOR))
        if transfer == STANDARD and orientation == "landscape":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            ordinary = _holds(plain, pictures, beats)
            assert ordinary[3:11] == pytest.approx([4] * 8, abs=0.08)
    facts = film_facts(made.film)
    assert (facts.width < facts.height) == (orientation == "portrait")
    assert facts.duration <= 60
    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
    assert plan is not None and not plan.units
    holds = _holds(made, pictures, beats)
    normal = holds[[1, 3, 9]].mean()
    assert holds[4:9].mean() < min(4.0, normal), holds
    assert holds[-2:].min() > normal, holds
    assert holds[0] > normal, holds
