"""A lively HLG film with themed moments keeps the groups the calm one has."""

from __future__ import annotations

import pytest

from tests.integration.features.hdr_films import HLG
from tests.integration.features.pace_films import (
    assert_a_lively_hdr_film_keeps_the_groups_of_a_calm_one,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]


def test_a_lively_hlg_film_keeps_the_groups_of_a_calm_one(themed_film):
    assert_a_lively_hdr_film_keeps_the_groups_of_a_calm_one(themed_film, HLG)
