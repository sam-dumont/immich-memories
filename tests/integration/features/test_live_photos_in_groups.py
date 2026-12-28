"""Groups in a film whose photos are all Live Photos that play: they show the photos, not the clips."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack

import pytest

from immich_memories.processing.group_grids import WALL
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import COLOURS, FilmSlice, make_film, slice_library
from tests.integration.features.group_films import (
    _FILM,
    _assert_plays,
    _groups,
    _in_sight,
    _only,
    _span,
    assert_groups_are_made_of_live_photos_that_play,
)
from tests.integration.features.hdr_films import STANDARD, live_clip

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

Made = Callable[[bool], FilmSlice]


@pytest.fixture(scope="module")
def made(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Made]:
    """The film of the library with walls: its photos as they are, or all of them playing."""
    films: dict[bool, FilmSlice] = {}
    libraries = ExitStack()

    def of(plays: bool) -> FilmSlice:
        if plays not in films:
            root = tmp_path_factory.mktemp("plays" if plays else "stands")
            clip = root / "live.mp4" if plays else None
            if clip:
                live_clip(clip, STANDARD)
            server = libraries.enter_context(slice_library(root, fake_immich, clip=clip))
            films[plays] = make_film(
                root, server, *_FILM, "--orientation", "portrait",
                effects=_only(WALL), env=outbound_trap.env(),
            )  # fmt: skip
        return films[plays]

    with libraries:
        yield of


@pytest.mark.feature("photos.groups")
def test_a_film_whose_photos_all_play_has_as_many_groups_as_one_of_plain_photos(made: Made):
    playing = made(True)

    assert_groups_are_made_of_live_photos_that_play(playing)
    assert len(_groups(playing)) == len(_groups(made(False)))


@pytest.mark.feature("photos.groups")
def test_the_film_shows_the_photo_in_the_group_and_plays_the_others(made: Made):
    playing = made(True)

    for unit in _groups(playing):
        # Its clip is grey: a photo is recognised by its colour.
        _assert_plays(playing, unit)
    grouped = {key for unit in _groups(playing) for key in unit.chosen}
    own = {row["asset_id"] for row in playing.cut["carriers"]} & COLOURS.keys()
    # From where the first group is over to the next one, or to the film's last picture.
    starts, ends = zip(*(_span(playing, unit) for unit in _groups(playing)), strict=True)
    first, last = ends[0] + 1.0, min((*starts[1:], playing.seconds - 3.0)) - 1.0
    assert last - first > 3
    assert own - grouped
    assert not any(_in_sight(playing, key, first, last) for key in own - grouped)
