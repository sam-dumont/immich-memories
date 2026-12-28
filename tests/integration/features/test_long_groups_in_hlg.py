"""A cloud, which needs a long film, and one large picture with small ones around it, in a finished
HLG film."""

from __future__ import annotations

import pytest

from immich_memories import generate_dynamic
from tests.integration.features.group_films import _BESIDE_LONG_FILMS, Film
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("effect", sorted(generate_dynamic._DRAWERS.keys() & _BESIDE_LONG_FILMS))
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, HLG)
