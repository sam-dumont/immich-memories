"""Each day of a recorded journey has its own map in a longer film. A file of its own: its film takes
CI minutes, and the tests of one file wait for each other."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import pytest

from immich_memories.tracks.routes import ROUTES_FILE
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.recordings import journey_files
from tests.integration.features.route_films import (
    ONLY_A_MAP,
    TRIP,
    assert_a_whole_map,
    maps_of,
    race_films,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with recordings")


@pytest.mark.feature("tracks.route-map")
def test_the_days_of_a_journey_each_have_a_map_of_their_own(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    make = race_films(tmp_path, fake_immich, outbound_trap)
    film, _, _ = make(
        journey_files(), about=TRIP, again=False, pictures=(), tiles=False,
        # Use the same journey cut as the HDR comparison. All recorded days are
        # available and the maps land beside photos with known colours.
        effects=ONLY_A_MAP, seconds=100, scan=True,
    )  # fmt: skip

    units = maps_of(film)
    days = [unit.options["day"] for unit in units]
    assert len(days) == len(set(days)) >= 2
    [saved] = {path.read_text() for path in film.home.root.rglob(ROUTES_FILE)}
    taken = {
        picture["asset_id"]: day["day"]
        for day in json.loads(saved)["days"]
        for picture in day["pictures"]
    }
    for unit in units:
        # Beside a photo of that day, with that day's way and, on plain paper, no letters but its
        # figures. A day the film has one photo of has its map right after it or before it.
        assert unit.options["day"] in {taken.get(key) for key in unit.beside}
        assert_a_whole_map(film, unit)
    # No two of them without at least a photo in between.
    starts = sorted((film.starts_at(unit), film.seconds_of(unit)) for unit in units)
    assert all(one + lasts + 1 < two for (one, lasts), (two, _) in pairwise(starts))
