"""A trip's maps with still title backgrounds, in a finished standard film."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import STANDARD
from tests.integration.features.maps_in_still_views import (
    assert_a_map_is_the_still_one_it_was,
    either_setting,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("maps.still-views"),
]


@either_setting
def test_a_map_is_the_still_one_it_was(
    asked: dict[str, Any],
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
):
    assert_a_map_is_the_still_one_it_was(tmp_path, fake_immich, outbound_trap, STANDARD, asked)
