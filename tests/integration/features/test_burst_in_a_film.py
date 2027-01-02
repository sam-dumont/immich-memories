"""A square moves across five photos of the same instant, then stands still."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    flat_hlg_video,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.integration.features.scripted_preparation import run_prepared

pytestmark = [
    pytest.mark.fake_immich_only("films a camera burst of its own"),
    pytest.mark.feature("photos.groups"),
]

_DAY = datetime(2031, 1, 1, 12, tzinfo=UTC)


def _photos(root: Path, transfer: str):
    # Different grain so the previews are sharp and the copies check can tell them apart.
    rng = np.random.default_rng(42)
    for n, offset in enumerate([-7200, -3600, 0, 1, 2, 3, 4, 3600, 7200]):
        key = f"picture-{n}"
        path = root / f"{key}.jpg"
        # Keep the burst out of the softest fraction of the day's photos.
        contrast = 180 if 0 <= offset <= 4 else 120
        image = Image.fromarray(rng.integers(40, 40 + contrast, (60, 60), dtype=np.uint8))
        image = image.resize((1500, 1500), Image.Resampling.NEAREST).convert("RGB")
        if 0 <= offset <= 4:
            left = 450 + 120 * offset
            image.paste((250, 10, 10), (left, 690, left + 120, 810))
        image.save(path)
        yield Picture(
            key,
            path.name,
            "still",
            (_DAY + timedelta(seconds=offset)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=1500,
            height=1500,
            source_id=key,
            source_file=str(path),
            is_favorite=offset == 4,
        )
    if transfer == HLG:
        # A film takes its HDR from its videos.
        path = root / "grey.mp4"
        flat_hlg_video(path, 500, 500)
        yield Picture(
            "clip",
            path.name,
            "video",
            (_DAY + timedelta(hours=3)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=1280,
            height=720,
            source_id="clip",
            source_file=str(path),
            is_favorite=True,
        )


def _centres(film: Path) -> np.ndarray:
    """Where the red square is in each frame of the finished film that shows it."""
    video = cv2.VideoCapture(str(film))
    centres = []
    try:
        while True:
            ok, frame = video.read()
            if not ok:
                break
            line = frame[frame.shape[0] // 2].astype(int)
            red = np.flatnonzero(line[:, 2] - line[:, 1] > 60)
            if len(red):
                assert 0 < red[0] < red[-1] < len(line) - 1
                centres.append(red.mean() / len(line))
    finally:
        video.release()
    return np.array(centres)


@pytest.mark.parametrize("orientation", ["landscape", "portrait", "square"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_a_burst_steps_across_the_screen_then_stays_on_the_chosen_photo(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    args = (
        "--memory-type",
        "special_day",
        "--day",
        _DAY.date().isoformat(),
        "--include-photos",
        "--no-music",
        "--duration",
        "20",
        "--orientation",
        orientation,
        "--transition",
        "cut",
        "--quiet",
    )
    env = outbound_trap.env() | (HDR_OUTPUT if transfer == HLG else {})
    env["IMMICH_MEMORIES_TITLE_SCREENS__ENABLED"] = "false"
    pictures = tuple(_photos(tmp_path, transfer))
    with library_with_held(tmp_path / "immich", fake_immich, pictures) as server:
        env["IMMICH_MEMORIES_EFFECTS__LEVEL"] = "medium"
        made = generate(home_on(tmp_path / "on", server, env), *args, runner=run_prepared)
        if transfer == STANDARD and orientation == "square":
            env["IMMICH_MEMORIES_EFFECTS__LEVEL"] = "off"
            plain = generate(home_on(tmp_path / "off", server, env), *args, runner=run_prepared)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in made.carriers] == [r["asset_id"] for r in plain.carriers]
            assert _centres(plain.film).min() > 0.55
    facts = film_facts(made.film)
    assert facts.duration <= 20
    assert (facts.width == facts.height) == (orientation == "square")
    assert (facts.width < facts.height) == (orientation == "portrait")
    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
    assert plan is not None
    assert [u.chosen for u in plan.units if u.effect == "burst"] == [("picture-6",)]
    centres = _centres(made.film)
    steps = np.split(centres, np.flatnonzero(np.abs(np.diff(centres)) > 0.03) + 1)
    assert len(steps) == 5
    assert all(2 <= len(step) <= 4 for step in steps[:-1])
    assert all(np.ptp(step) < 0.01 for step in steps)
    assert np.all(np.diff([step.mean() for step in steps]) > 0.03)
    assert len(steps[-1]) >= facts.fps
