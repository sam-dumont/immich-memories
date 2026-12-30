"""The map of a recorded route on plain paper, in a finished HLG film, and the photos beside it."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.route_map.names import ROUTE_TILTED
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.route_maps_in_hdr import (
    assert_a_route_map_is_as_bright_as_in_a_standard_film,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording"),
    pytest.mark.feature("hdr.route-map"),
]


def test_a_route_map_on_paper_is_as_bright_as_in_a_standard_film(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    assert_a_route_map_is_as_bright_as_in_a_standard_film(
        tmp_path, fake_immich, outbound_trap, HLG, ROUTE_TILTED, ground=False
    )
