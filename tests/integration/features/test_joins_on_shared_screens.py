"""The joins of a trip where one screen is shared by photos from two towns."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES, Picture, Place, _utc
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, slice_library
from tests.integration.features.join_films import (
    _EVERYWHERE,
    _TRIP,
    _assert_every_join_is_drawn,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


def _by_the_fjord(source: str, when: str, place: Place) -> Picture:
    """A tall photo of the fixture library, taken on its trip at another moment."""
    [photo] = (picture for picture in ALL_PICTURES if picture.asset_id == source)
    name = f"fjord-{when[8:].replace(':', '')}"
    return replace(
        photo,
        asset_id=name,
        filename=f"{name}.jpg",
        taken_at=_utc(f"{when}:00"),
        scene=f"fjord-{when[8:10]}",
        place=place,
        zone=place.zone,
        source_id=source,
        is_favorite=True,
        story_key=None,
        drop_reason=None,
    )


@pytest.mark.feature("render.shared-joins")
def test_a_trip_keeps_its_joins_where_a_screen_is_shared_by_photos_from_two_towns(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The film is in the first town already and has no card that day, so the second photo would
    get one if it had a screen of its own. It once cost the film every effect."""
    town = Place(67.93, 13.09, "Moskenes", "Norway", "Europe/Oslo")
    next_town = Place(67.935, 13.095, "Reine", "Norway", "Europe/Oslo")
    night_before = _by_the_fjord("home-0703-duden-04", "2025-07-20T23:30", town)
    morning = (
        _by_the_fjord("home-0703-duden-07", "2025-07-21T05:05", town),
        _by_the_fjord("home-0703-duden-00", "2025-07-21T05:25", next_town),
    )
    more = (night_before, *morning)
    with slice_library(tmp_path / "library", fake_immich, marked=True, more=more) as server:
        film = make_film(
            tmp_path, server, *_TRIP, "--duration", "60", effects=_EVERYWHERE,
            env=outbound_trap.env(),
        )  # fmt: skip

    order = [row["asset_id"] for row in film.cut["carriers"]]
    assert order.index(morning[0].asset_id) == order.index(night_before.asset_id) + 1, order
    shared = [set(row.get("slot") or ()) for row in film.cut["carriers"]]
    assert {photo.asset_id for photo in morning} in shared, shared
    _assert_every_join_is_drawn(film)
