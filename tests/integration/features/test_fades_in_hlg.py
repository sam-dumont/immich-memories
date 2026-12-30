"""The fades in a finished HLG film: from one shot to the next as evenly as in a standard one."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import Film
from tests.integration.features.hdr_films import HLG
from tests.integration.features.joins_in_hdr import (
    assert_a_fade_goes_evenly,
    assert_the_ending_goes_evenly_to_white,
    assert_the_title_shades_its_picture_as_in_a_standard_film,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_a_fade_goes_from_one_shot_to_the_next_as_evenly_as_in_a_standard_film(hdr_film: Film):
    assert_a_fade_goes_evenly(hdr_film, HLG)


@pytest.mark.feature("hdr.effects")
def test_the_ending_goes_to_white_as_evenly_as_in_a_standard_film(hdr_film: Film):
    assert_the_ending_goes_evenly_to_white(hdr_film, HLG)


@pytest.mark.feature("hdr.effects")
def test_the_picture_behind_the_title_looks_as_in_a_standard_film(hdr_film: Film):
    assert_the_title_shades_its_picture_as_in_a_standard_film(hdr_film, HLG)
