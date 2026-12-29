"""Pictures that take turns on the whole screen, or show over a photo, in upright and wide films."""

from __future__ import annotations

import pytest

from tests.integration.features.group_films import (
    _OVER_THE_SCREEN,
    Film,
    _assert_belong_together,
    _assert_plays_between_its_shots,
    _assert_shows_groups,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_BOTH = pytest.mark.parametrize("orientation", ["portrait", "landscape"])
_KINDS = pytest.mark.parametrize("kind", sorted(_OVER_THE_SCREEN))


@pytest.mark.feature("photos.groups")
@_BOTH
@_KINDS
def test_a_film_shows_groups_around_its_own_photos(film: Film, kind: str, orientation: str):
    _assert_shows_groups(film, kind, orientation)


@pytest.mark.feature("photos.groups")
@_BOTH
@_KINDS
def test_a_film_without_themes_has_groups_whose_pictures_belong_together(
    film: Film, kind: str, orientation: str
):
    _assert_belong_together(film, kind, orientation)


@pytest.mark.feature("photos.groups")
@_KINDS
def test_a_group_plays_between_the_shots_its_photos_stood_between(film: Film, kind: str):
    _assert_plays_between_its_shots(film, kind, "portrait")
