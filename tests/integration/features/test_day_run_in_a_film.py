"""Read a day number off each full-screen picture of a finished month film."""

import json
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.processing.group_grids import STILLS
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import LENGTH_IS_THE_APPS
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
    pytest.mark.fake_immich_only("serves a month of numbered photos"),
    pytest.mark.feature("photos.groups"),
]


def _month(root, orientation, transfer):
    rng = np.random.default_rng(42)
    for day in range(1, 32):
        key = f"day-{day}"
        clip = day == 31 and transfer == HLG
        width, height = (1280, 720) if clip or orientation == "landscape" else (720, 1280)
        if clip:
            path = root / f"{key}.mp4"
            flat_hlg_video(path, 500, 500)
        else:
            path = root / f"{key}.jpg"
            grain = rng.integers(30, 220, (60, 60), dtype=np.uint8)
            image = Image.fromarray(grain).resize((width, height), Image.Resampling.NEAREST)
            image = image.convert("RGB")
            # Five red or grey squares spell the day in binary across the middle.
            for bit in range(5):
                colour = (245, 20, 20) if day & 1 << bit else (120, 120, 120)
                x, y = width * (bit + 3) // 10, height // 2
                image.paste(colour, (x - 30, y - 30, x + 30, y + 30))
            image.save(path)
        yield Picture(
            key,
            path.name,
            "video" if clip else "still",
            datetime(2011, 1, day, 12, tzinfo=UTC).isoformat(),
            "",
            "",
            None,
            zone="UTC",
            width=width,
            height=height,
            source_id=key,
            source_file=str(path),
            is_favorite=day in {1, 16, 31},
        )


def _day_at(film, at):
    frame = frame_at(film, at)
    red = frame[len(frame) // 2, :, 2]
    return sum(1 << bit for bit in range(5) if red[len(red) * (bit + 3) // 10] > 600)


def _times(film):
    return json.loads((film.parent / "run_metadata.json").read_text())["shot_times"]


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_five_days_play_in_order_two_beats_apart(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    args = (
        *("--memory-type", "monthly_highlights", "--year", "2011", "--month", "1"),
        *("--duration", "30", "--include-photos", "--orientation", orientation),
        *("--transition", "cut", "--no-music", "--quiet"),
    )
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false"}
    if transfer == HLG:
        env |= HDR_OUTPUT
    pictures = tuple(_month(tmp_path, orientation, transfer))
    runner = partial(run_prepared, before=LENGTH_IS_THE_APPS)
    with library_with_held(tmp_path / "immich", fake_immich, pictures) as server:
        home = home_on(tmp_path / "on", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "medium"})
        made = generate(home, *args, runner=runner)
        if transfer == STANDARD and orientation == "portrait":
            home = home_on(
                tmp_path / "off", server, env | {"IMMICH_MEMORIES_EFFECTS__LEVEL": "off"}
            )
            plain = generate(home, *args, runner=runner)
            assert read_dynamic_plan(Path(plain.plan["__attempt_dir__"])) is None
            assert [r["asset_id"] for r in plain.carriers] == [r["asset_id"] for r in made.carriers]
            plain_times = _times(plain.film)
            for row in plain.carriers:
                key = row["asset_id"]
                start, length = plain_times[key]
                assert key == f"day-{_day_at(plain.film, start + length / 2)}"

    facts = film_facts(made.film)
    assert facts.duration <= 30 * 1.16
    assert (facts.width < facts.height) == (orientation == "portrait")
    if transfer == HLG:
        assert_hdr(made.film, HLG)
    else:
        assert_standard(made.film)
    plan = read_dynamic_plan(Path(made.plan["__attempt_dir__"]))
    assert plan is not None
    [unit] = [u for u in plan.units if u.effect == STILLS and u.options.get(TIME_PASSES)]
    start, length = _times(made.film)[unit.key]
    days = [_day_at(made.film, start + beat * length / 11) for beat in (1, 3, 5, 7, 9)]
    assert days == sorted(set(days))
    assert [f"day-{day}" for day in days] == [*unit.extra, *unit.chosen]
