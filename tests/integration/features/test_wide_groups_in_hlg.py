"""Groups of pictures in a finished HLG film that is wider than it is high.

A cloud and a carousel have a file of their own: `test_wide_long_groups_in_hlg.py`.
"""

from __future__ import annotations

import pytest

from immich_memories import generate_dynamic
from tests.integration.features.group_films import (
    _IN_FILMS_OF_THEIR_OWN,
    _IN_LONG_FILMS,
    _IN_TURN,
    Film,
)
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize(
    "effect",
    sorted(generate_dynamic._DRAWERS.keys() - _IN_TURN - _IN_LONG_FILMS - _IN_FILMS_OF_THEIR_OWN),
)
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, HLG, "landscape")
