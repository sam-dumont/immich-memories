"""Groups in films wider than they are high."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import (
    _BESIDE,
    Film,
    _assert_belong_together,
    _assert_shows_groups,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _BESIDE)
def test_a_wide_film_shows_groups_around_its_own_photos(film: Film, kind: str):
    _assert_shows_groups(film, kind, "landscape")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _BESIDE)
def test_a_wide_film_without_themes_has_groups_whose_pictures_belong_together(
    film: Film, kind: str
):
    _assert_belong_together(film, kind, "landscape")
