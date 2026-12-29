"""Groups in films wider than they are high.

A cloud and a carousel have a file of their own: `test_wide_long_groups_in_a_film.py`.
"""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import (
    _BESIDE,
    _IN_LONG_FILMS,
    _IN_TURN,
    _OVER_THE_SCREEN,
    Film,
    _assert_belong_together,
    _assert_shows_groups,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_KINDS = [k for k in _BESIDE if k not in _OVER_THE_SCREEN | _IN_LONG_FILMS | _IN_TURN]


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _KINDS)
def test_a_wide_film_shows_groups_around_its_own_photos(film: Film, kind: str):
    _assert_shows_groups(film, kind, "landscape")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _KINDS)
def test_a_wide_film_without_themes_has_groups_whose_pictures_belong_together(
    film: Film, kind: str
):
    _assert_belong_together(film, kind, "landscape")
