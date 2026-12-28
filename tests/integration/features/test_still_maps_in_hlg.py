"""The still map a trip without a home opens on, in a finished HLG film."""

from __future__ import annotations

import pytest

from tests.integration.features.hdr_films import HLG
from tests.integration.features.trip_maps_in_hdr import (
    Film,
    assert_a_map_is_as_bright_as_in_a_standard_film,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("hdr.trip-maps"),
]


def test_a_still_map_is_as_bright_as_in_a_standard_film(trip: Film):
    assert_a_map_is_as_bright_as_in_a_standard_film(trip, HLG, home=False)
