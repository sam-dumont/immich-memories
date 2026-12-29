"""Pictures that take turns on the whole screen, or show over a photo, in finished wide HLG films."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import _OVER_THE_SCREEN, Film
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("effect", sorted(_OVER_THE_SCREEN))
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, HLG, "landscape")
