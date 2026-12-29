"""A lively film of two minutes keeps the groups of a calm one too."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.pace_films import assert_keeps_the_groups_of_a_calm_one

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]


def test_a_long_lively_film_keeps_the_groups_of_a_calm_one(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
):
    assert_keeps_the_groups_of_a_calm_one(tmp_path, fake_immich, outbound_trap, "landscape", 120)
