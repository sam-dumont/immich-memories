"""Every group of pictures in a finished HLG film: its HDR marks, and each picture in its colour.

The cases are the groups this version draws, read from the app: a new one has its case from the
first day, and fails it until the film shows it. The others have files of their own:
`test_carousel_in_hlg.py` and `test_long_groups_in_hlg.py`.
"""

from __future__ import annotations

import pytest

from immich_memories import generate_dynamic
from immich_memories.processing.group_grids import WALL
from tests.integration.features.group_films import (
    _BESIDE_LONG_FILMS,
    _IN_FILMS_OF_THEIR_OWN,
    _IN_TURN,
    Film,
    assert_groups_are_made_of_live_photos_that_play,
)
from tests.integration.features.hdr_effects import (
    assert_shows_each_picture_as_it_is_on_its_own,
    assert_the_ground_is_as_light_as_in_a_standard_film,
)
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize(
    "effect",
    sorted(
        generate_dynamic._DRAWERS.keys() - _IN_TURN - _BESIDE_LONG_FILMS - _IN_FILMS_OF_THEIR_OWN
    ),
)
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, HLG)


@pytest.mark.feature("hdr.effects")
def test_the_ground_of_a_group_is_as_light_as_in_a_standard_film(hdr_film: Film):
    assert_the_ground_is_as_light_as_in_a_standard_film(hdr_film, HLG)


@pytest.mark.feature("hdr.effects")
def test_a_group_shows_the_photos_of_live_photos_that_play(hdr_film: Film):
    """Each in the colour its photo has in a film that shows it as a photo."""
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, WALL, HLG, plays=True)

    made = hdr_film(WALL, HLG, plays=True)
    assert_groups_are_made_of_live_photos_that_play(made)
