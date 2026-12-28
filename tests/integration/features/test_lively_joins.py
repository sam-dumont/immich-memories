"""Which joins a film without captions gets, found by the app itself, in the finished file.

The joins one by one are in test_shared_joins.py.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest

from immich_memories.analysis.dynamic.units import JOIN
from immich_memories.processing.drawn_joins import PUNCH, WHIP
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    make_film,
    slice_library,
    stretches_apart,
)
from tests.integration.features.scripted_preparation import SCRIPTED_HEADS

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")

# No groups in either film: one stays longer than its photo alone, and the films are compared frame
# by frame.
_JOINS_ALONE = """
from immich_memories.analysis.dynamic import step

step._MAKERS = (step.shared_joins,)
"""
_NOWHERE = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with slice_library(tmp_path_factory.mktemp("library"), fake_immich, marked=True) as server:
        yield server


@pytest.mark.feature("render.shared-joins")
def test_a_film_of_play_dives_or_swings_without_a_language_model_or_a_graphics_chip(
    tmp_path, library, outbound_trap: OutboundTrap
):
    """The Basic tier, where no picture has a caption: the small classifiers say what goes on."""
    labels = json.dumps({asset_id: {"activity": "playing"} for asset_id in COLOURS})
    machine = {SCRIPTED_HEADS: labels, "IMMICH_FORCE_CPU": "1"}
    env = outbound_trap.env() | machine
    film, plain = (
        make_film(tmp_path / name, library, *_YEAR, "--duration", "75", effects=effects, env=env)
        for name, effects in (("film", _JOINS_ALONE), ("plain", _NOWHERE))
    )

    joins = [unit.effect for unit in film.plan.units if unit.kind == JOIN]
    assert set(joins) & {PUNCH, WHIP}, joins
    # One may turn into a video, whose colours nobody knows: each join is where the same film
    # without them shows something else.
    assert len(stretches_apart(film.film, plain.film, by=12)) == len(joins)
