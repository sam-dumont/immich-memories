"""Walls and mosaics in finished films: planned, drawn, on screen, and still there next time.

Each film is a whole `generate` on the fixture library with this version's own maker and drawer.
A group that any step on the way drops, or that shows other pictures than planned, fails here:
two such faults only showed in whole films, one in the pick of photos and one in their dates.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise

import numpy as np
import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
    make_film,
    slice_library,
)
from tests.integration.features.group_films import (
    _FILM,
    _assert_plays,
    _edited,
    _frame,
    _groups,
    _length,
    _only,
    _replaceable,
    _span,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


Film = Callable[..., FilmSlice]


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    made: dict[tuple[str, str], FilmSlice] = {}
    # The libraries stay up: a saved film asks for its pictures again.
    libraries = ExitStack()

    def of(kind: str, orientation: str) -> FilmSlice:
        if (kind, orientation) not in made:
            root = tmp_path_factory.mktemp(f"{kind}-{orientation}")
            server = libraries.enter_context(slice_library(root, fake_immich))
            made[kind, orientation] = make_film(
                root, server, *_FILM, "--orientation", orientation,
                effects=_only(kind, orientation), env=outbound_trap.env(),
            )  # fmt: skip
        return made[kind, orientation]

    with libraries:
        yield of


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(("kind", "orientation"), [("wall", "portrait"), ("mosaic", "portrait")])
def test_a_film_shows_groups_around_its_own_photos(film: Film, kind: str, orientation: str):
    made = film(kind, orientation)

    for unit in _groups(made):
        assert unit.effect == kind
        assert len(unit.extra) >= 8
        _assert_plays(made, unit)


def _have_one_thing_in_common(asset_ids: Iterable[str]) -> bool:
    """Whether these are of one person or town, or of one outing: a day on which nobody put the
    camera away for three hours between the first of them and the last. By the library's own
    facts, not by what the app made of them."""
    library = {picture.asset_id: picture for picture in LIBRARY}
    group = [library[asset_id] for asset_id in asset_ids]
    if set.intersection(*(set(picture.people) for picture in group)):
        return True
    if len({picture.place.city if picture.place else picture.asset_id for picture in group}) == 1:
        return True
    first, last = min(p.local_at for p in group), max(p.local_at for p in group)
    out = sorted(p.local_at for p in LIBRARY if first <= p.local_at <= last)
    hours = [datetime.fromisoformat(at) for at in out]
    return first[:10] == last[:10] and all(b - a <= timedelta(hours=3) for a, b in pairwise(hours))


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(("kind", "orientation"), [("wall", "portrait"), ("mosaic", "portrait")])
def test_a_film_without_themes_has_groups_whose_pictures_belong_together(
    film: Film, kind: str, orientation: str
):
    """Nobody tells this film what it is about. Its groups have a subject all the same: pictures
    that only have their days in common are none."""
    for unit in _groups(film(kind, orientation)):
        assert _have_one_thing_in_common(row.asset_id for row in unit.pictures), unit


def _seen(made: FilmSlice, asset_id: str, start: float, end: float) -> bool:
    """Whether the film shows this still between two of its seconds."""
    return any(
        colour_share(_frame(made, second), asset_id) >= 0.05
        for second in np.arange(max(0.0, start), end, 0.5)
    )


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(("kind", "orientation"), [("wall", "portrait"), ("mosaic", "portrait")])
def test_a_group_plays_between_the_shots_its_photos_stood_between(
    film: Film, kind: str, orientation: str
):
    made = film(kind, orientation)
    shots = [row["asset_id"] for row in made.cut["carriers"]]
    for unit in _groups(made):
        at = [shots.index(key) for key in unit.chosen]
        starts, ends = _span(made, unit)
        # The nearest stills around it: a video keeps its own pictures and can't be recognised.
        before = [key for key in shots[: min(at)] if key in COLOURS][-1:]
        after = [key for key in shots[max(at) + 1 :] if key in COLOURS][:1]
        assert before or after
        for key in before:
            assert _seen(made, key, starts - 15, starts + 1), key
        for key in after:
            assert _seen(made, key, ends - 1, ends + 15), key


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
