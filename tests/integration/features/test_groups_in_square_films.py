"""Groups in square films."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import (
    _BESIDE,
    _OVER_THE_SCREEN,
    Film,
    _assert_shows_groups,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", sorted(_BESIDE.keys() - _OVER_THE_SCREEN))
def test_a_square_film_shows_groups_around_its_own_photos(film: Film, kind: str):
    _assert_shows_groups(film, kind, "square")
