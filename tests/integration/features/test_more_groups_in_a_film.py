"""The groups of pictures `test_groups_in_a_film.py` leaves out: a cloud, a carousel, large and small."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import (
    _BESIDE,
    _FILMED_FIRST,
    _OVER_THE_SCREEN,
    Film,
    _assert_belong_together,
    _assert_plays_between_its_shots,
    _assert_shows_groups,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_OTHERS = [kind for kind in _BESIDE if kind not in {*_FILMED_FIRST, *_OVER_THE_SCREEN}]


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _OTHERS)
def test_a_film_shows_groups_around_its_own_photos(film: Film, kind: str):
    _assert_shows_groups(film, kind, "portrait")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _OTHERS)
def test_a_film_without_themes_has_groups_whose_pictures_belong_together(film: Film, kind: str):
    _assert_belong_together(film, kind, "portrait")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _OTHERS)
def test_a_group_plays_between_the_shots_its_photos_stood_between(film: Film, kind: str):
    _assert_plays_between_its_shots(film, kind, "portrait")
