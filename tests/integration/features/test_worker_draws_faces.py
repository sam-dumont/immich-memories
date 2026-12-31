"""A run of faces from a render worker: frame by frame the film made without a worker."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.face_run_in_hdr import library_in
from tests.integration.features.film_slice import make_film
from tests.integration.features.hdr_films import HDR_OUTPUT, PQ
from tests.integration.features.test_face_run_in_a_film import _ASKED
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
def test_a_worker_draws_the_years_of_a_face(
    tmp_path: Path, root: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_in(PQ, tmp_path / "library", fake_immich) as named, with_uuids(named) as server:
        made = make_film(
            root, server, *_ASKED, "--duration", "90", effects=KNOWS_UUIDS,
            env=outbound_trap.env() | HDR_OUTPUT,
        )  # fmt: skip
        there = by_a_worker(made)

    assert "face_run" in {unit.effect for unit in made.plan.units}
    assert_same_picture(made.film, there, PQ)
