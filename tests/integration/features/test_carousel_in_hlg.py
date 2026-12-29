"""Groups whose pictures come one after the other, in a finished HLG film."""

from __future__ import annotations

import pytest

from immich_memories import generate_dynamic
from tests.integration.features.carousel_in_hdr import (
    assert_the_cards_beside_the_middle_one_keep_their_light,
)
from tests.integration.features.group_films import _IN_TURN, _OVER_THE_SCREEN, Film
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize(
    "effect", sorted(generate_dynamic._DRAWERS.keys() & (_IN_TURN - _OVER_THE_SCREEN))
)
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, HLG)


@pytest.mark.feature("hdr.effects")
def test_the_cards_beside_the_middle_one_keep_as_much_light_as_in_a_standard_film(hdr_film: Film):
    assert_the_cards_beside_the_middle_one_keep_their_light(hdr_film, HLG)
