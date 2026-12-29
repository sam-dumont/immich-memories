"""A video that changes speed in a finished HLG film: its own colours at every speed."""

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.runner_films import assert_a_ramp_keeps_the_colours_of_its_clip

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("render.speed-ramp")
def test_a_ramp_keeps_the_colours_of_its_clip(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    assert_a_ramp_keeps_the_colours_of_its_clip(tmp_path, fake_immich, outbound_trap, HLG)
