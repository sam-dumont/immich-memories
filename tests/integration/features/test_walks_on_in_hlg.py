"""The light and the colours of an HLG film while somebody walks out of one video into the next."""

from __future__ import annotations

import pytest

from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.walk_films import (
    _WALKS,
    assert_keeps_its_light_and_colours_through_the_change,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.found-joins"),
]


@pytest.mark.parametrize(
    "walks",
    [(_WALKS, 2, "walk-brick", "walk-snow"), (_WALKS, 2, "walk-brick"), (_WALKS, 2, "walk-snow")],
    ids=["hdr-to-hdr", "hdr-to-standard", "standard-to-hdr"],
    indirect=True,
)
def test_the_film_keeps_its_light_and_its_colours_through_the_change(
    tmp_path, walks, outbound_trap: OutboundTrap
):
    assert_keeps_its_light_and_colours_through_the_change(tmp_path, walks, outbound_trap, HLG)
