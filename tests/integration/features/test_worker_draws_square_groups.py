"""A year's square film with effects from a render worker: frame by frame the film made without one."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import STANDARD
from tests.integration.features.worker_groups import assert_groups_alike

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.worker-effects")
def test_a_worker_draws_the_groups_and_joins_of_a_square_film(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    assert_groups_alike(tmp_path, fake_immich, outbound_trap, STANDARD, "square")
