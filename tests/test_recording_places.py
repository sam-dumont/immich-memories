"""Names at the watch's first and last fixes, independent of where the photos were taken."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from immich_memories.analysis.events.recording import cut_recording, recording_for
from immich_memories.analysis.places.geocoder import PlaceGeocoder
from immich_memories.api.models import ExifInfo
from immich_memories.config import Config
from immich_memories.db import open_store
from immich_memories.tracks.files import Span
from immich_memories.tracks.index import Read, TrackIndex, Waiting
from immich_memories.tracks.kept_lines import packed
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Line
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.reading import Recording, TrackKind
from immich_memories.tracks.routes import ROUTES_FILE
from tests.conftest import make_asset
from tests.tracks.outings import film, photos
from tests.tracks.test_matching import EASY_RIDE, RACE, record_parts

_START = (20.001, 30.001)
_END = (20.101, 30.101)


@pytest.fixture
def ride(tmp_path, monkeypatch):
    # WHY: each ride needs its own store, including the places a previous run cached.
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{tmp_path / 'store.db'}")
    config = Config()
    config.title_screens.locale = "fr"
    start = datetime(2031, 3, 5, 9, tzinfo=UTC)
    finish = start + timedelta(hours=1)
    line = Line.of([(start.timestamp(), *_START, None), (finish.timestamp(), *_END, None)])
    read = Read(
        "ride",
        kind=TrackKind.GPX,
        spans=(Span(line.start, line.end, line.metres),),
        lines=packed([Recording(line, "cycling")]),
    )
    TrackIndex(open_store(config)).add(Waiting(100, 1, "rides", "ride.gpx"), read)
    photo = make_asset("photo", file_created_at=start)
    photo.exif_info = ExifInfo(city="Millbank", latitude=20.002, longitude=30.002)
    day = {
        "metres": line.metres,
        "length_by": "line",
        "pictures": [{"asset_id": photo.id}],
        "pieces": [
            {"track_id": read.id, "start": line.start, "end": line.end, "clock_difference": 0}
        ],
        "places": [{"asset_ids": [photo.id], "latitude": 20.002, "longitude": 30.002}],
    }
    (tmp_path / ROUTES_FILE).write_text(json.dumps({"days": [day]}))
    return config, [SimpleNamespace(asset=photo)]


def test_event_search_gets_the_races_own_recording(tmp_path):
    tracks = TrackLibrary(tmp_path / "tracks")
    _, race = record_parts(tracks, EASY_RIDE, RACE)
    taken = photos(race, 12)
    routes, _ = match_tracks(tracks, replace(film(taken), is_one_event=True))
    routes.save(tmp_path)
    assets = [
        make_asset(f.asset_id, file_created_at=datetime.fromtimestamp(f.taken, UTC)) for f in taken
    ]

    found = recording_for(tmp_path, assets, TrackIndex(open_store()))

    assert found is not None
    assert found.sport == "cycling"
    assert found.metres == 40_000
    assert found.local_start == race[0].time.replace(tzinfo=None)


def test_the_cached_town_of_each_fix_wins_even_with_a_different_photo_or_none(tmp_path, ride):
    config, clips = ride
    config.network.geocoding = True
    # WHY: populate the real cache without a geocoding service.
    places = PlaceGeocoder(
        open_store(config), "fr", lambda lat, _lon: {"city": "Oakford" if lat == 20 else "Lakebury"}
    )
    places.address(20.003, 30.003)
    places.address(20.103, 30.103)

    found = cut_recording(tmp_path, clips, config, private=False)

    assert found and found.places == (("Oakford", _START), ("Lakebury", _END))
    assert "Oakford" not in repr(found)
    assert cut_recording(tmp_path, clips, config, private=True) is None


def test_saved_immich_town_centres_can_name_the_ends_with_geocoding_off(tmp_path, ride):
    config, clips = ride
    config.network.geocoding = False
    # WHY: a cache from an earlier run must stay unused after the owner turns geocoding off.
    PlaceGeocoder(open_store(config), "fr", lambda *_: {"city": "Unused"}).address(*_START)
    route = tmp_path / ROUTES_FILE
    saved = json.loads(route.read_text())
    day = saved["days"][0]
    day["places"][0].update(latitude=20.1, longitude=30.1)
    route.write_text(json.dumps(saved))

    found = cut_recording(tmp_path, clips, config, private=False)

    # The picture is beside the start but Immich places its town at the finish.
    assert found and found.places == (("Millbank", _END),)


def test_another_cell_or_a_distant_town_cannot_name_an_end(tmp_path, ride):
    config, clips = ride
    config.network.geocoding = True
    # WHY: the geocoder cache holds a neighbouring cell only.
    PlaceGeocoder(open_store(config), "fr", lambda *_: {"town": "Nextdoor"}).address(20.01, 30)
    route = tmp_path / ROUTES_FILE
    saved = json.loads(route.read_text())
    saved["days"][0]["places"][0].update(latitude=20.05, longitude=30.05)
    route.write_text(json.dumps(saved))

    found = cut_recording(tmp_path, clips, config, private=False)

    assert found and not found.places
