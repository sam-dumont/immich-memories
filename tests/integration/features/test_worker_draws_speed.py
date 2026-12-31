"""A video that changes speed from a render worker: frame by frame the film made without a worker."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from immich_memories.processing.speed_ramp import SPEED_RAMP
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film
from tests.integration.features.hdr_films import HDR_OUTPUT, HLG
from tests.integration.features.runner_films import ONLY_RAMPS, YEAR, library_with_runners
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    by_a_worker,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

# WHY: machines measure the runner's peak up to a tenth of a second apart. At the speeds the seed
# draws for these ids there is room for a ramp at one of those moments only; at the middle ones
# there is at each. Which speeds a ramp has is `tests/integration/features/test_speed_ramp.py`'s.
_MIDDLE_SPEEDS = """
from immich_memories.analysis.dynamic import speed_ramps

speed_ramps._VARIES = 0.0
"""


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    yield tmp_path / "film"


@pytest.mark.feature("render.worker-effects")
def test_a_worker_draws_a_video_that_changes_speed(
    tmp_path: Path, root: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with (
        library_with_runners(tmp_path / "library", fake_immich, transfer=HLG) as named,
        with_uuids(named) as server,
    ):
        made = make_film(
            root, server, *YEAR, "--duration", "60",
            effects=KNOWS_UUIDS + ONLY_RAMPS + _MIDDLE_SPEEDS,
            env=outbound_trap.env() | HDR_OUTPUT,
        )  # fmt: skip
        there = by_a_worker(made)

    assert SPEED_RAMP in {unit.effect for unit in made.plan.units}
    assert_same_picture(made.film, there, HLG)
