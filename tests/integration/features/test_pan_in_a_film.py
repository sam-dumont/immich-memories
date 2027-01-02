"""A swing continues two real pans, from the saved plan to the frames of the film."""

from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.processing.drawn_joins import WHIP
from tests.e2e.fake_library import Picture
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves three textured pans"),
    pytest.mark.feature("render.shared-joins"),
]

_DAY = "2024-02-11"


def _pan(root, n, size, transfer):
    key = f"pan-{n}"
    colour = [(90, 160, 90), (200, 80, 80), (80, 140, 210)][n]
    path = pan_video(
        root / f"{key}.mp4", "left", size=size, hlg=transfer == HLG, colour=colour, seconds=6
    )
    return Picture(
        asset_id=key,
        filename=path.name,
        kind="video",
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


def _swing(film):
    # The outgoing red view slides to the right as the blue one arrives from the left.
    frames = frames_of(film, rate=30)
    cr = frames[:, 24:72, :, 2]
    left = np.median(cr[:, :, :10], axis=(1, 2))
    right = np.median(cr[:, :, -10:], axis=(1, 2))
    return np.flatnonzero((left < 480) & (right > 600))


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_a_whip_follows_the_pan_in_both_videos(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    size = (720, 1280) if orientation == "portrait" else (1280, 720)
    clips = tuple(_pan(tmp_path, n, size, transfer) for n in range(3))
    args = (
        *("--start", _DAY, "--end", _DAY, "--duration", "25"),
        *("--orientation", orientation, "--transition", "cut", "--no-music", "--quiet"),
    )
    env = outbound_trap.env()
    if transfer == HLG:
        env |= HDR_OUTPUT
    with library_with_held(tmp_path / "immich", fake_immich, clips) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args)
        assert [r["asset_id"] for r in made.carriers] == [clip.asset_id for clip in clips]
        plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
        assert plan is not None
        assert [u.chosen for u in plan.units if u.effect == WHIP and u.options["slant"] == 0] == [
            ("pan-1", "pan-2")
        ]
        if transfer == HLG:
            assert_hdr(made.film, HLG)
        else:
            assert_standard(made.film)
        assert len(_swing(made.film)) >= 3
        if transfer == STANDARD and orientation == "portrait":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in plain.carriers] == [r["asset_id"] for r in made.carriers]
            assert not len(_swing(plain.film))
