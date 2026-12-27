"""Films where something is missing: groups play without it, or plain shots play instead."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
    make_film,
    slice_library,
)
from tests.integration.features.group_films import (
    _FILM,
    _ONLY,
    _assert_plays,
    _frame,
    _groups,
    _length,
    _only,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


_PROCESSOR_ONLY = {"IMMICH_FORCE_CPU": "1"}


# An install that reads dates and places only, not even with the small checks on the processor.
_NOTHING_READ = """
from immich_memories.config import tiers
tiers.TIERS["basic"][tiers._PREPARATION] = "metadata_only"
"""


_NOTHING_DRAWN = """
from immich_memories import generate_dynamic


def _no_room(*_asked):
    raise OSError("no space left on device")


generate_dynamic._DRAWERS = dict.fromkeys(generate_dynamic._DRAWERS, _no_room)
"""


def _assert_photos_play(made: FilmSlice, photos: set[str]) -> None:
    looks = [_frame(made, second) for second in np.arange(0, _length(made), 0.5)]
    for key in photos:
        assert any(colour_share(look, key) > 0.3 for look in looks), key


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", ["wall"])
def test_a_film_has_groups_without_a_graphics_chip_or_a_model_that_answers(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, kind: str
):
    """The small checks every install makes on its processor are enough to add pictures."""
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_only(kind), env=outbound_trap.env() | _PROCESSOR_ONLY,
        )  # fmt: skip

    assert "left out" not in made.result.output
    for unit in _groups(made):
        _assert_plays(made, unit)


@pytest.mark.feature("photos.groups")
def test_pictures_nobody_checked_are_in_no_group(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """An install that reads no pictures can't tell a private one: its film has plain shots."""
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_NOTHING_READ, env=outbound_trap.env() | _PROCESSOR_ONLY,
        )  # fmt: skip

    assert not [unit for unit in made.plan.units if unit.kind == "group"]
    assert not list(made.drawings.glob("*.mp4"))
    _assert_photos_play(made, {row["asset_id"] for row in made.cut["carriers"]} & COLOURS.keys())


@pytest.mark.feature("photos.groups")
def test_a_group_that_cannot_be_drawn_leaves_its_photos_in_the_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_only("wall") + _NOTHING_DRAWN,
            env=outbound_trap.env() | _PROCESSOR_ONLY,
        )  # fmt: skip

    groups = _groups(made)
    assert f"{len(groups)} of the cut's effects are left out" in made.result.output
    _assert_photos_play(made, {key for unit in groups for key in unit.chosen})


# WHY: this version has no heavy effect; calling one so shows what each tier does with it. The GPU
# tier's caption service isn't there in a test, so its pictures are prepared as on Basic.
_HEAVY = """
from immich_memories.analysis.dynamic import cost
from immich_memories.config.tiers import TIERS
cost.COSTS = {**cost.COSTS, "mosaic": cost.Cost.HEAVY}
TIERS["gpu"] = TIERS["basic"]
"""


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(("tier", "shown"), [("basic", set()), ("gpu", {"mosaic"})])
def test_the_chosen_tier_decides_whether_a_heavy_effect_is_in_the_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, tier, shown
):
    env = outbound_trap.env() | {"IMMICH_MEMORIES_TIER": tier, "IMMICH_FORCE_CPU": "1"}
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=_HEAVY + _ONLY.format(kind="mosaic"), env=env,
        )  # fmt: skip

    groups = [unit for unit in made.plan.units if unit.kind == "group"]
    assert {unit.effect for unit in groups} == shown
    for unit in groups:
        _assert_plays(made, unit)


@pytest.mark.feature("photos.groups")
def test_without_the_memory_for_a_group_the_film_is_made_of_plain_shots(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    small = """
from immich_memories.processing import memory_budget as budgets
budgets.memory_budget = lambda *_root: budgets.MemoryBudget(2 * 2**30, "container limit")
from immich_memories.analysis.dynamic import many_pictures
many_pictures.memory_budget = budgets.memory_budget
"""
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_FILM, "--orientation", "portrait",
            effects=small, env=outbound_trap.env(),
        )  # fmt: skip

    # Not planned, rather than lost at the render: no shot is longer or shorter for a group.
    assert not [unit for unit in made.plan.units if unit.kind == "group"]
    assert not made.plan.lengths
    assert not made.drawings.exists()
    assert _length(made) > 30
