"""The maps of a trip that leaves home, in a finished HLG film, and the shots beside them."""

from __future__ import annotations

import pytest

from tests.integration.features.hdr_films import HLG
from tests.integration.features.trip_maps_in_hdr import (
    Film,
    assert_a_map_is_as_bright_as_in_a_standard_film,
    assert_the_shots_beside_a_map_keep_their_colours,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("hdr.trip-maps"),
]


def test_a_flight_is_as_bright_as_in_a_standard_film(trip: Film):
    assert_a_map_is_as_bright_as_in_a_standard_film(trip, HLG, home=True)


def test_the_shots_beside_a_map_keep_their_colours(trip: Film):
    assert_the_shots_beside_a_map_keep_their_colours(trip, HLG)
