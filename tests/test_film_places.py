"""The app names a film's places once, for its own render or a worker's (#3245)."""

from __future__ import annotations

import logging
from datetime import date
from uuid import uuid4

import pytest

from immich_memories.api.models import AssetFace, ExifInfo, Person
from immich_memories.config import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_film_places import FilmPlaces, ShotPlace
from immich_memories.generate_settings import announce_title_source, build_title_settings
from immich_memories.processing.assembly_config import TitleScreenSettings
from immich_memories.processing.planned_clips import planned_clips
from immich_memories.processing.remote_render_plan import build_render_request
from tests.conftest import make_clip


@pytest.fixture
def trip(tmp_path) -> GenerationParams:
    config = Config()
    config.title_screens.locale = "en"
    config.network.map_tiles = True
    clips = [make_clip(str(uuid4()), duration=5.0) for _ in range(2)]
    # Immich says the next town for the first shot and nothing for the second.
    clips[0].asset.exif_info = ExifInfo(
        latitude=10.0, longitude=20.0, city="Nexttown", place_name="Realtown"
    )
    clips[1].asset.exif_info = ExifInfo(latitude=12.0, longitude=22.0, place_name="Hamlet")
    return GenerationParams(
        clips=clips,
        output_path=tmp_path / "film.mp4",
        config=config,
        memory_type="trip",
        memory_preset_params={
            "location_name": "Somewhere",
            "trip_start": date(2026, 1, 1),
            "trip_end": date(2026, 1, 4),
        },
        add_place_overlay=True,
    )


def test_the_plan_carries_the_resolved_captions_and_stops(trip):
    places = build_render_request(trip)["places"]

    assert [shot["caption"] for shot in places["shots"].values()] == ["Realtown", "Hamlet"]
    assert [shot["name"] for shot in places["shots"].values()] == ["Realtown", "Hamlet"]
    assert [stop["name"] for stop in places["trip_stops"]] == ["Realtown", "Hamlet"]


def test_a_privacy_film_sends_the_invented_place_for_every_named_shot(trip):
    trip.privacy_mode = True

    shots = list(build_render_request(trip)["places"]["shots"].values())

    assert len({shot["name"] for shot in shots}) == 1
    assert shots[0]["name"] not in (None, "Nexttown", "Realtown", "Hamlet")


def test_given_stops_are_flown_to_as_they_are(trip, tmp_path):
    trip.film_places = FilmPlaces(
        {clip.asset.id: ShotPlace("Elsewhere", "Elsewhere") for clip in trip.clips},
        ((11.0, 21.0, "Given stop"),),
    )
    rows = build_render_request(trip)["plan"]["clips"]

    titles = build_title_settings(trip, trip.config, planned_clips(trip, rows, tmp_path))

    assert titles is not None
    assert titles.trip_locations == [(11.0, 21.0)]
    assert titles.trip_location_names == ["Given stop"]


def test_a_worker_says_where_the_title_came_from_without_quoting_it(caplog):
    from immich_memories.tracking import RunTracker

    tracker = RunTracker("20260101_100000_abcd", capture_system=False)
    tracker.start_run(memory_type="trip")
    settings = TitleScreenSettings(title_source="place", trip_title_text="A WEEK SOMEWHERE")

    with caplog.at_level(logging.INFO):
        announce_title_source(settings, tracker, quoted=False)

    assert "Opening title from place: the app's text" in caplog.text
    assert "SOMEWHERE" not in caplog.text


def test_a_location_cards_file_name_holds_no_place():
    from immich_memories.titles.trip_service import location_card_stem

    assert location_card_stem("Realtown").startswith("location_")
    assert "Realtown" not in location_card_stem("Realtown")
    assert location_card_stem("Realtown") != location_card_stem("Hamlet")


def test_planned_clips_carry_the_faces_immich_holds_before_anything_is_drawn(trip, tmp_path):
    face = {
        "id": "f1",
        "boundingBoxX1": 1,
        "boundingBoxY1": 1,
        "boundingBoxX2": 9,
        "boundingBoxY2": 9,
        "imageWidth": 10,
        "imageHeight": 10,
    }
    trip.clips[0].asset.people = [
        Person(id=f"p{i}", name=f"Someone {i}", faces=[AssetFace(**face | {"id": f"f{i}"})])
        for i in range(3)
    ]
    rows = build_render_request(trip)["plan"]["clips"]

    crowd, empty = planned_clips(trip, rows, tmp_path)

    assert (len(crowd.known_faces.faces), len(empty.known_faces.faces)) == (3, 0)
