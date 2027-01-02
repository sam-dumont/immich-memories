"""The lead photo of an existing pair has the screen to itself before and after the slide."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import make_film
from tests.integration.features.group_films import _span
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
    flat_hlg_video,
    frame_at,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.integration.features.scripted_preparation import run_prepared

pytestmark = [
    pytest.mark.fake_immich_only("serves a pair of coloured photos between grey ones"),
    pytest.mark.feature("photos.groups"),
]

_DAY = datetime(2031, 1, 1, 12, tzinfo=UTC)


def _pictures(root, orientation, transfer):
    rng = np.random.default_rng(42)
    # A red photo and a green one a minute apart are the only pair of the opposite shape.
    # Eight pictures leave the pair its time. A ninth could fill a closing wall.
    for n, minute in enumerate((-180, -120, -60, 0, 1, 60, 120, 180)):
        key = f"picture-{n}"
        video = n == 7 and transfer == HLG
        wide = (orientation == "landscape") != (n in (3, 4))
        width, height = (1200, 900) if wide else (900, 1200)
        if video:
            path = root / f"{key}.mp4"
            flat_hlg_video(path, 500, 500)
            width, height = 1280, 720
        else:
            path = root / f"{key}.jpg"
            # Keep the pair out of the softest fraction of the day's photos.
            grain = rng.integers(25, 180 if n in (3, 4) else 130, (60, 60), dtype=np.uint8)
            rgb = np.repeat(grain[..., None], 3, axis=2)
            if n == 3:
                rgb[:, :, 0] += 74
            elif n == 4:
                rgb[:, :, 1] += 74
            Image.fromarray(rgb).resize((width, height), Image.Resampling.NEAREST).save(path)
        yield Picture(
            key,
            path.name,
            "video" if video else "still",
            (_DAY + timedelta(minutes=minute)).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=width,
            height=height,
            source_id=key,
            source_file=str(path),
            is_favorite=n in (3, 7),
        )


def _red(frame):
    return (frame[:, :, 2] > 530).mean()


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_a_partner_slides_beside_the_photo_the_cut_already_paired_it_with(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    args = (
        "--memory-type", "special_day", "--day", _DAY.date().isoformat(),
        "--duration", "32", "--include-photos", "--orientation", orientation, "--transition", "cut",
    )  # fmt: skip
    env = outbound_trap.env() | {
        "IMMICH_MEMORIES_EFFECTS__LEVEL": "medium",
        "IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false",
    }
    if transfer == HLG:
        env |= HDR_OUTPUT
    pictures = tuple(_pictures(tmp_path, orientation, transfer))
    with library_with_held(tmp_path / "immich", fake_immich, pictures) as server:
        made = make_film(tmp_path / "on", server, *args, env=env, strict=True)
        rows = made.cut["carriers"]
        pair = ["picture-3", "picture-4"]
        assert pair in [r.get("slot") for r in rows]
        [unit] = [unit for unit in made.plan.units if unit.effect == "split"]
        assert list(unit.chosen) == pair and not unit.extra
        if transfer == STANDARD and orientation == "portrait":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args, "--no-music", "--quiet", runner=run_prepared)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [(r["asset_id"], r.get("slot")) for r in plain.carriers] == [
                (r["asset_id"], r.get("slot")) for r in rows
            ]
            times = json.loads((plain.film.parent / "run_metadata.json").read_text())["shot_times"]
            start, length = times[pair[0]]
            assert times[pair[1]] == times[pair[0]]
            for at in (1.2, length - 1.2):
                assert 0.4 < _red(frame_at(plain.film, start + at)) < 0.6

    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    facts = film_facts(made.film)
    assert (facts.width < facts.height) == (orientation == "portrait")
    assert facts.duration <= 32
    start, end = _span(made, unit)
    beat = (end - start) / unit.beats
    for at in (1, 9):
        assert _red(frame_at(made.film, start + beat * at)) > 0.9
    for at in (2.5, 7.5):
        assert 0.63 < _red(frame_at(made.film, start + beat * at)) < 0.87
    for at in (3.5, 6.5):
        frame = frame_at(made.film, start + at * beat)
        halves = np.split(frame, 2, axis=int(orientation == "landscape"))
        first, second = sorted(halves, key=_red)
        assert _red(second) > 0.95 and (first[:, :, 2] < 490).mean() > 0.95
