"""Live Photos in groups from a render worker: frame by frame the film made without a worker."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, slice_library
from tests.integration.features.group_films import _FILM, _only
from tests.integration.features.hdr_films import STANDARD, live_clip
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    by_a_worker,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    yield tmp_path / "film"


@pytest.mark.feature("render.worker-effects")
def test_a_worker_draws_groups_of_live_photos_that_play(
    tmp_path: Path, root: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """Which of them may stand still is something only the app knows."""
    clip = tmp_path / "live.mp4"
    live_clip(clip, STANDARD)
    with (
        slice_library(tmp_path / "library", fake_immich, clip=clip) as named,
        with_uuids(named) as server,
    ):
        made = make_film(
            root, server, *_FILM, "--orientation", "portrait",
            effects=KNOWS_UUIDS + _only("quick_stills"), env=outbound_trap.env(),
        )  # fmt: skip
        there = by_a_worker(made)

    assert "quick_stills" in {unit.effect for unit in made.plan.units}
    assert_same_picture(made.film, there, STANDARD)
