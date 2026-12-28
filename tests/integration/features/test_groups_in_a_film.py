"""Groups of pictures in finished films: planned, drawn, on screen, and still there next time.

Each film is a whole `generate` on the fixture library with this version's own maker and drawer.
A group that any step on the way drops, or that shows other pictures than planned, fails here:
two such faults only showed in whole films, one in the pick of photos and one in their dates.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
import yaml

from tests.integration.features.film_slice import (
    colour_share,
)
from tests.integration.features.group_films import (
    _FILMED_FIRST,
    Film,
    _assert_belong_together,
    _assert_plays,
    _assert_plays_between_its_shots,
    _assert_shows_groups,
    _edited,
    _frame,
    _groups,
    _length,
    _replaceable,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _FILMED_FIRST)
def test_a_film_shows_groups_around_its_own_photos(film: Film, kind: str):
    _assert_shows_groups(film, kind, "portrait")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize("kind", _FILMED_FIRST)
def test_a_film_without_themes_has_groups_whose_pictures_belong_together(film: Film, kind: str):
    _assert_belong_together(film, kind, "portrait")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(("kind", "orientation"), [(kind, "portrait") for kind in _FILMED_FIRST])
def test_a_group_plays_between_the_shots_its_photos_stood_between(
    film: Film, kind: str, orientation: str
):
    _assert_plays_between_its_shots(film, kind, orientation)


@pytest.mark.feature("photos.groups")
def test_shots_that_share_a_screen_still_do_in_a_film_with_groups(film: Film):
    pairs = film("wall", "portrait")

    shared = {tuple(row["slot"]) for row in pairs.cut["carriers"] if len(row["slot"] or ()) > 1}
    assert shared
    looks = [_frame(pairs, second) for second in np.arange(0, _length(pairs), 0.5)]
    for slot in shared:
        assert any(all(colour_share(look, key) > 0.3 for key in slot) for look in looks), slot


@pytest.mark.feature("photos.groups")
def test_a_joined_cut_is_never_a_groups_own(film: Film):
    """The same film has both: every join plays between two shots, away from the groups."""
    joined = 0
    for kind in ("wall", "mosaic"):
        made = film(kind, "portrait")
        joins = [unit for unit in made.plan.units if unit.kind == "join"]
        grouped = {key for unit in _groups(made) for key in unit.chosen}
        assert not grouped & {key for unit in joins for key in unit.chosen}
        joined += len(joins)
    assert joined


@pytest.mark.feature("photos.groups")
def test_a_saved_film_shows_its_groups_again(film: Film):
    made = film("mosaic", "portrait")

    again = made.again()

    for unit in _groups(made):
        _assert_plays(again, unit)


@pytest.mark.feature("photos.groups")
def test_a_group_whose_own_photo_was_replaced_gives_way_to_plain_shots(film: Film):
    made = film("wall", "portrait")
    rows = {row["asset_id"]: row for row in made.cut["carriers"]}
    unit, (old, new) = next(
        (unit, pair)
        for unit in _groups(made)
        for pair in _replaceable(made, [rows[key] for key in unit.chosen])
    )

    edited = _edited(made, {old: new})

    assert not replace(edited, drawings=made.drawings).shows(unit)
    for other in _groups(made):
        if other != unit:
            _assert_plays(edited, other)


@pytest.mark.feature("photos.groups")
def test_with_effects_off_every_shot_plays_on_its_own(film: Film):
    made = film("wall", "portrait")
    config = yaml.safe_load(made.home.config_path.read_text())
    made.home.write_config({**config, "effects": {"enabled": False}})
    try:
        plain = made.again()
    finally:
        made.home.write_config(config)

    # Looked for as the first film drew them: this one drew none.
    plain = replace(plain, drawings=made.drawings)
    assert not any(plain.shows(unit) for unit in _groups(made))
