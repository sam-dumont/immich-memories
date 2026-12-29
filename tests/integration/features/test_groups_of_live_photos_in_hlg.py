"""A wall of Live Photos that play, in a finished HLG film."""

from __future__ import annotations

import pytest

from immich_memories.processing.group_grids import WALL
from tests.integration.features.group_films import (
    Film,
    assert_groups_are_made_of_live_photos_that_play,
)
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_a_group_shows_the_photos_of_live_photos_that_play(hdr_film: Film):
    """Each in the colour its photo has in a film that shows it as a photo."""
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, WALL, HLG, plays=True)

    made = hdr_film(WALL, HLG, plays=True)
    assert_groups_are_made_of_live_photos_that_play(made)
