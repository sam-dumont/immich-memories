"""An outing that stood out has its map inside a longer film:
from the track files in the owner's folder to the frames of the finished film."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.recordings import (
    RACE_DAY,
    commute_files,
    race_files,
)
from tests.integration.features.route_films import (
    MONTH,
    RaceFilm,
    assert_a_whole_map,
    maps_of,
    race_films,
    shots_of,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with recordings")


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


@pytest.mark.feature("tracks.route-map")
def test_a_month_shows_the_route_of_the_one_outing_that_stood_out(make):
    files = race_files() | commute_files()
    film, _, again = make(files, about=MONTH, seconds=130)
    bare, _, _ = make({}, name="bare", about=MONTH, seconds=130, again=False)

    [unit] = maps_of(film)
    assert unit.options["day"] == RACE_DAY
    assert all(key.startswith("race-") for key in unit.beside)
    # It is a part of the month, which goes on around it.
    order = shots_of(film)
    assert {key for key in order if not key.startswith("race-")}
    assert unit.beside[1] != order[-1] or len(order) > 2
    # The photos gave it their time: all of them are there, and the film is at most a sixth longer.
    assert order == shots_of(bare)
    assert bare.seconds - 1 <= film.seconds <= bare.seconds * 1.16 + 1
    assert_a_whole_map(film, unit)
    assert_a_whole_map(again, unit)


@pytest.mark.feature("tracks.route-map")
def test_a_month_of_ordinary_outings_is_the_film_it_is_without_them(make):
    ordinary, _, _ = make(commute_files(), name="ordinary", about=MONTH, seconds=60, again=False)
    bare, _, _ = make({}, name="bare", about=MONTH, seconds=60, again=False)

    assert not maps_of(ordinary)
    assert shots_of(ordinary) == shots_of(bare)
    assert ordinary.film.read_bytes() == bare.film.read_bytes()
