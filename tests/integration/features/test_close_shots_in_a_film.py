"""Read each numbered object off the finished film, including the photo it ends on."""

from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.processing.group_grids import STILLS
from tests.features.cli_harness import film_facts
from tests.integration.features.film_slice import LENGTH_IS_THE_APPS
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    STANDARD,
    assert_hdr,
    assert_standard,
)
from tests.integration.features.real_editor import generate, home_on, library_with_held
from tests.integration.features.scripted_preparation import run_prepared
from tests.integration.features.test_day_run_in_a_film import _day_at, _month, _times

pytestmark = [
    pytest.mark.fake_immich_only("serves numbered photos with scripted frame kinds"),
    pytest.mark.feature("photos.groups"),
]


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("transfer", [STANDARD, HLG], ids=["sdr", "hlg"])
def test_quick_stills_show_the_small_things_before_the_film_photo(
    tmp_path, fake_immich, outbound_trap, orientation, transfer
):
    # Under a fortnight, so the run of one picture per day cannot take the group's time.
    pictures = tuple(
        replace(row, is_favorite=day in {19, 23, 28, 30, 31})
        for day, row in enumerate(_month(tmp_path, orientation, transfer), 1)
        if day >= 19
    )
    heads = {
        f"day-{day}": {"frame_kind": "meaningful_record" if day % 2 else "lone_everyday_object"}
        for day in (20, 21, 22, 24, 25, 26, 27, 29)
    }
    runner = partial(run_prepared, before=LENGTH_IS_THE_APPS, heads=heads)
    args = (
        *("--memory-type", "monthly_highlights", "--year", "2011", "--month", "1"),
        *("--duration", "30", "--include-photos", "--orientation", orientation),
        *("--transition", "cut", "--no-music", "--quiet"),
    )
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TITLE_SCREENS__ENABLED": "false"}
    if transfer == HLG:
        env |= HDR_OUTPUT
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
            for key, (start, length) in _times(plain.film).items():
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
    [unit] = [
        u
        for u in plan.units
        if u.effect == STILLS and u.options.get(TIME_PASSES) and set(u.extra) <= heads.keys()
    ]
    assert 3 <= len(unit.extra) <= 5
    assert set(unit.extra).isdisjoint(r["asset_id"] for r in made.carriers)
    start, length = _times(made.film)[unit.key]
    beats = 2 * len(unit.pictures) + 1
    days = [_day_at(made.film, start + beat * length / beats) for beat in range(1, beats, 2)]
    assert days == sorted(set(days))
    assert [f"day-{day}" for day in days] == [*unit.extra, *unit.chosen]
