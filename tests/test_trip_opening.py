"""How long the opening map of a recorded trip lasts, and which of its stops are named on it."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.processing.trip_opening import trip_opening
from immich_memories.titles.map_hops import named_stops
from immich_memories.tracks.routes import FilmRoutes, Role
from immich_memories.tracks.trip_way import TripWay

# Invented stops: north along one side, back south along the other.
STOPS = [(50.0, 10.0), (54.0, 11.0), (58.0, 12.0), (60.0, 9.0), (57.0, 6.0), (52.0, 6.5)]
JOURNEY = TripWay(FilmRoutes(Role.CENTRE))


class TestWhichStopsAreNamed:
    def test_the_ends_always_are(self):
        assert named_stops(STOPS, 2) == [0, 5]

    def test_two_beside_each_other_are_not_both_named_before_one_far_away(self):
        places = [(50.0, 10.0), (60.0, 9.0), (60.05, 9.0), (55.0, 16.0), (52.0, 6.5)]

        named = named_stops(places, 4)

        assert named[0] == 0 and named[-2:] == [3, 4] and len(named) == 4


def _trip(**settings) -> TitleScreenSettings:
    given = {
        "memory_type": "trip",
        "trip_locations": STOPS,
        "trip_location_names": [f"Place {n}" for n in range(len(STOPS))],
        "trip_title_text": "A TRIP",
        "home_lat": 48.0,
        "home_lon": 8.0,
        "map_tiles": True,
        "show_location_cards": False,
        "locale": "en",
        "trip_way": JOURNEY,
    }
    return TitleScreenSettings(**{**given, **settings})


def _clips(seconds: float) -> list[AssemblyClip]:
    return [AssemblyClip(Path(), 4.0, asset_id=f"clip-{n}") for n in range(round(seconds / 4))]


class TestHowLongTheOpeningIs:
    @pytest.mark.parametrize("stops", [2, 3, 6])
    def test_the_point_always_has_the_same_time_for_all_of_the_way(self, stops):
        opening = trip_opening(_clips(300), _trip(trip_locations=STOPS[:stops]))

        assert opening is not None
        assert opening.seconds == pytest.approx(16)
        assert opening.travels == pytest.approx(6.6)
        assert len(opening.named) == min(stops, 5)

    def test_a_film_too_short_for_it_opens_with_the_flight(self):
        assert trip_opening(_clips(44), _trip()) is None
        assert trip_opening(_clips(52), _trip()) is not None

    def test_the_maps_take_no_more_than_a_quarter_of_the_film(self):
        for seconds in range(12, 200, 8):
            opening = trip_opening(_clips(seconds), _trip())
            if opening is not None:
                assert opening.seconds / (opening.seconds + seconds) <= 0.25 + 1e-6

    @pytest.mark.parametrize("way", [None, TripWay(FilmRoutes(Role.HIGHLIGHTS))])
    def test_only_a_trip_recorded_as_a_journey_opens_on_its_way(self, way):
        assert trip_opening(_clips(300), _trip(trip_way=way)) is None

    def test_a_trip_to_one_place_has_none(self):
        assert trip_opening(_clips(300), _trip(trip_locations=STOPS[:1])) is None
