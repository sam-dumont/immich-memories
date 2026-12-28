"""The joins in a finished HLG film: its HDR marks, the shots beside them, and the light they leave."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import Film
from tests.integration.features.hdr_films import HLG
from tests.integration.features.joins_in_hdr import (
    assert_a_join_meets_the_shots_beside_it,
    assert_an_inset_leaves_its_light_behind_it,
    assert_the_bands_round_a_colour_shape_are_as_light,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_a_join_meets_the_shots_beside_it_in_their_own_colours(hdr_film: Film):
    assert_a_join_meets_the_shots_beside_it(hdr_film, HLG)


@pytest.mark.feature("hdr.effects")
def test_an_inset_leaves_as_much_light_behind_it_as_in_a_standard_film(hdr_film: Film):
    assert_an_inset_leaves_its_light_behind_it(hdr_film, HLG)


@pytest.mark.feature("hdr.effects")
def test_the_bands_round_a_colour_shape_are_as_light_as_in_a_standard_film(hdr_film: Film):
    assert_the_bands_round_a_colour_shape_are_as_light(hdr_film, HLG)
