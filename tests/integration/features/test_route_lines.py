"""The line on the map of a finished film is as long as the distance beside it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.recordings import (
    race_files,
    race_pictures,
)
from tests.integration.features.route_films import (
    RaceFilm,
    draws_what_it_says,
    maps_of,
    race_films,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording")


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


@pytest.mark.feature("tracks.route-map")
@pytest.mark.parametrize(
    ("round_trip", "shown", "within"),
    [(True, 25, 1.0), (False, 24, 1.0), (False, 25, 0.5)],
    ids=["round trip, two photos at the finish", "one photo there", "none after half-way"],
)
def test_the_line_is_as_long_as_its_figure_however_the_photos_end(make, round_trip, shown, within):
    pictures = race_pictures(round_trip=round_trip, within=within)[:shown]
    film, _, _ = make(race_files(round_trip=round_trip), again=False, pictures=pictures)

    # Where the map comes back all of the line is there at the end.
    *_, unit = maps_of(film)
    ends = film.starts_at(unit) + film.seconds_of(unit)
    draws_what_it_says(film, ends - 1.8, 360 if round_trip else 270)
