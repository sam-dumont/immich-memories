"""The light and the colours of a PQ film and a standard one while somebody walks into the next video."""

from __future__ import annotations

import pytest

from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import PQ, STANDARD
from tests.integration.features.walk_films import (
    _WALKS,
    assert_keeps_its_light_and_colours_through_the_change,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.found-joins"),
]


@pytest.mark.parametrize(
    ("walks", "transfer"),
    [((_WALKS, 2, "march"), PQ), ((_WALKS, 2), STANDARD)],
    ids=["pq", "standard"],
    indirect=["walks"],
)
def test_the_film_keeps_its_light_and_its_colours_through_the_change(
    tmp_path, walks, outbound_trap: OutboundTrap, transfer
):
    assert_keeps_its_light_and_colours_through_the_change(tmp_path, walks, outbound_trap, transfer)
