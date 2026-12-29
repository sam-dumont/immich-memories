"""The map of a recorded route in an HLG film from a render worker: frame by frame the one
made without a worker."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.worker_routes import assert_route_alike

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.worker-effects")
def test_a_worker_draws_the_map_of_a_recorded_route_in_hlg(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    assert_route_alike(tmp_path, fake_immich, outbound_trap, HLG)
