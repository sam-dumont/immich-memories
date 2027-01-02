"""Three lights on a line. Only the middle one is close to the camera."""

from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    frames_of,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.iphone_photo import depth_photo
from tests.panning_video import pan_video

pytestmark = [
    pytest.mark.fake_immich_only("serves a synthetic HEIC with a depth image"),
    pytest.mark.feature("photos.parallax"),
]

_DAY = "2024-02-13"


def _takes(root, size, transfer):
    width, height = size
    for n, colour in enumerate(
        ((200, 80, 80), (90, 160, 90), None, (190, 170, 80), (80, 140, 210))
    ):
        key = f"take-{n}"
        if colour is not None:
            path = pan_video(
                root / f"{key}.mp4", "slow", size=size, hlg=transfer == HLG, colour=colour
            )
        else:
            # Give Immich a JPEG preview. Only the original contains a depth map.
            path = root / "preview.jpg"
            picture = Image.new("RGB", size, (50, 50, 50))
            depth = Image.new("L", size, 128)
            for x, z in ((0.15, 0), (0.65, 255), (0.85, 0)):
                cx, cy = round(x * width), height // 2
                ImageDraw.Draw(picture).ellipse((cx - 12, cy - 12, cx + 12, cy + 12), "white")
                radius = round(width * 0.08)
                depth.paste(z, (cx - radius, 0, cx + radius, height))
            picture.save(path)
            depth_photo(root / "portrait.HEIC", picture, depth)
        yield Picture(
            key,
            path.name if colour else "portrait.HEIC",
            "video" if colour else "still",
            f"{_DAY}T1{n}:00:00.000Z",
            key,
            key,
            None,
            width=width,
            height=height,
            size=size,
            source_id=key,
            source_file=str(path),
            seconds=6,
            is_favorite=True,
        )


def _relative_motion(made, size):
    # Two six-second videos around one four-second photo.
    assert film_facts(made.film).duration == pytest.approx(16, abs=0.15)
    first, last = 6.15, 9.85

    def centres(at):
        light = frames_of(made.film, at, 0.1, size=size)[0, :, :, 0]
        # A plain pan takes the middle light well past its starting position.
        bright = (light > (light.max() + light.min()) / 2).astype(np.uint8)
        _, _, stats, points = cv2.connectedComponentsWithStats(bright)
        lights = points[1:][np.argsort(stats[1:, cv2.CC_STAT_AREA])[-3:]]
        return lights[np.argsort(lights[:, 0])]

    # A normal pan or zoom keeps the middle light 5/7 of the way along the line.
    left, middle, right = centres(last) - centres(first)
    return np.linalg.norm(middle - (2 * left + 5 * right) / 7)


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_a_portrait_photo_moves_at_two_depths(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    size = (360, 640) if orientation == "portrait" else (640, 360)
    pictures = tuple(_takes(tmp_path, size, transfer))
    args = (
        "--start",
        _DAY,
        "--end",
        _DAY,
        "--orientation",
        orientation,
        "--transition",
        "cut",
        "--no-music",
        "--quiet",
    )
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false"}
    if transfer == HLG:
        env |= HDR_OUTPUT
    with (
        library_with_held(tmp_path / "immich", fake_immich, pictures) as server,
        server.serving({"take-2": tmp_path / "portrait.HEIC"}),
    ):
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "light"})
        made = generate(home, *args)
        chosen = [row["asset_id"] for row in made.carriers]
        assert chosen == ["take-0", "take-2", "take-4"]
        plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
        assert plan is not None
        assert [unit.key for unit in plan.units if unit.effect == "parallax"] == ["take-2"]
        if transfer == HLG:
            assert_hdr(made.film, HLG)
        else:
            assert_standard(made.film)
        assert _relative_motion(made, size) > 1.5
        if transfer == STANDARD and orientation == "landscape":
            plain = generate(
                home_on(tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}),
                *args,
            )
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [row["asset_id"] for row in plain.carriers] == chosen
            assert _relative_motion(plain, size) < 1
