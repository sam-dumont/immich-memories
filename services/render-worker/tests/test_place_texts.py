"""A film names the same places on the render worker as in the app (#3245).

The worker fetched each picture from Immich again and named it by Immich's city, so shots
the app had named showed the next town, or nothing.
"""

import json
import logging
from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
from test_app_handoff import manual_params, round_trip
from test_native_integration import GPU, _serve, _source_clip

from conftest import render_request_body

# Immich's own answer per shot: the next town for the first, none for the second.
IMMICH_CITIES = ("Nexttown", None, "Fartown", "Fartown")
POINTS = ((10.0, 20.0), (10.5, 20.5), (12.0, 22.0), (12.0, 22.0))
RESOLVED = {10.0: "Realtown", 10.5: "Hamlet", 12.0: "Fartown"}
ALL_NAMES = ("Realtown", "Hamlet", "Fartown", "Nexttown", "Homecity", "Freedonia")


def _immich_asset(asset_id, index):
    taken = f"2026-01-0{index + 1}T12:00:00.000Z"
    return {
        "id": asset_id,
        "type": "VIDEO",
        "duration": "00:00:03",
        "originalFileName": "source.mp4",
        "width": 320,
        "height": 180,
        "fileCreatedAt": taken,
        "fileModifiedAt": taken,
        "localDateTime": taken,
        "updatedAt": taken,
        "exifInfo": {
            "latitude": POINTS[index][0],
            "longitude": POINTS[index][1],
            "city": IMMICH_CITIES[index],
            "country": "Freedonia" if IMMICH_CITIES[index] else None,
        },
    }


@pytest.fixture
def geocoder(monkeypatch):
    """The app's geocoder; ``asked`` holds the points it was asked about."""
    from immich_memories.analysis.places import geocoder as module

    asked = []

    def fetch(latitude, longitude):
        asked.append((latitude, longitude))
        return {"village": RESOLVED[latitude], "state": "Province"}

    # WHY: CLDR knows no invented country, and a real one has no business in this file.
    for part, answer in (
        ("is_country", lambda name: name == "Freedonia"),
        ("country_code", lambda name: "FD" if name == "Freedonia" else None),
    ):
        monkeypatch.setattr(f"immich_memories.generate_captions.{part}", answer)
    # WHY: Nominatim is an outside host; its answers per point are the input here.
    monkeypatch.setattr(module, "nominatim_fetch", lambda *_: fetch)
    return asked


def _film(tmp_path, *, metadata=None, **changes):
    from immich_memories.api.models import Asset, VideoClipInfo

    metadata = metadata or [_immich_asset(str(uuid4()), index) for index in range(4)]
    params = manual_params(tmp_path)
    params.config.network.geocoding = True
    params.config.title_screens.locale = "en"
    clips = [
        VideoClipInfo(asset=Asset.model_validate(row), duration_seconds=3, width=320, height=180)
        for row in metadata
    ]
    changes = {"add_place_overlay": True, "add_date_overlay": True} | changes
    return replace(params, clips=clips, clip_segments={}, **changes)


def _drawn_texts(params, tmp_path):
    """What a render draws for these params: captions, card names and the map's stops."""
    from immich_memories.generate_captions import locality_place_names, prepare_location_captions
    from immich_memories.generate_settings import build_title_settings
    from immich_memories.processing.clip_caption import captions_for_timeline
    from immich_memories.processing.planned_clips import planned_clips

    rows = [
        {"asset_id": clip.asset.id, "start": 0, "end": 3, "render_mode": "motion"}
        for clip in params.clips
    ]
    clips = locality_place_names(params, planned_clips(params, rows, tmp_path))
    titles = build_title_settings(params, params.config, clips)
    captioned = prepare_location_captions(params, clips, title_settings=titles)
    locale = params.config.title_screens.locale
    return {
        "captions": captions_for_timeline(captioned, place=True, locale_code=locale),
        "cards": [clip.location_name for clip in clips],
        "stops": (titles.trip_locations, titles.trip_location_names) if titles else None,
        "still map": titles.trip_still if titles else None,
    }


def test_the_worker_draws_the_captions_the_app_draws(tmp_path, geocoder):
    params = _film(tmp_path)

    in_the_app = _drawn_texts(params, tmp_path)
    received, _ = round_trip(params, tmp_path)
    answered = len(geocoder)
    on_the_worker = _drawn_texts(received, tmp_path)

    assert on_the_worker == in_the_app
    assert [caption.place for caption in on_the_worker["captions"]] == [
        "Realtown, Freedonia",
        "Hamlet",
        "Fartown",
        "",
    ]
    assert not received.config.network.geocoding
    assert len(geocoder) == answered


def test_the_worker_neither_asks_for_the_home_country_nor_shows_it(tmp_path, geocoder, monkeypatch):
    from immich_memories import generate_captions

    params = _film(tmp_path)
    asked = []
    # WHY: the home country is an Immich request, which the app alone should make.
    monkeypatch.setattr(
        generate_captions, "known_home_country", lambda _config: asked.append(1) or "FD"
    )

    received, _ = round_trip(params, tmp_path)
    in_the_plan = len(asked)
    on_the_worker = _drawn_texts(received, tmp_path)

    assert on_the_worker["captions"][0].place == "Realtown"
    assert len(asked) == in_the_plan


@pytest.fixture
def close_stops(tmp_path, geocoder, monkeypatch):
    """A trip whose first three stops are close together, with a map to open on."""
    import test_place_texts

    near = [(10.0, 20.0), (10.02, 20.02), (10.04, 20.04), (12.0, 22.0)]
    monkeypatch.setattr(test_place_texts, "POINTS", near)
    monkeypatch.setattr(
        test_place_texts, "RESOLVED", {10.0: "One", 10.02: "Two", 10.04: "Three", 12.0: "Fartown"}
    )
    params = _film(tmp_path, memory_type="trip")
    params.config.title_screens.enabled = True
    params.config.network.map_tiles = True
    return params


def test_the_opening_flight_names_the_stops_the_app_grouped(tmp_path, close_stops):
    """Three close stops become one, under a name only the geocoder's answer holds."""
    home = {"home_lat": 30.0, "home_lon": 40.0}
    params = replace(close_stops, memory_preset_params=home)

    in_the_app = _drawn_texts(params, tmp_path)
    received, body = round_trip(params, tmp_path)
    on_the_worker = _drawn_texts(received, tmp_path)

    assert on_the_worker["stops"] == in_the_app["stops"]
    assert on_the_worker["still map"] is in_the_app["still map"] is None
    assert [stop["name"] for stop in body["places"]["trip_stops"]] == [
        "Province",
        "Fartown, Freedonia",
    ]


def test_a_map_that_stands_still_shows_the_stops_the_app_would(tmp_path, close_stops):
    """Without a known home, one of three close stops stands for them all, on both sides."""
    in_the_app = _drawn_texts(close_stops, tmp_path)
    received, _ = round_trip(close_stops, tmp_path)
    on_the_worker = _drawn_texts(received, tmp_path)

    assert on_the_worker["stops"] == in_the_app["stops"]
    assert on_the_worker["still map"] == in_the_app["still map"]
    _, names = on_the_worker["stops"]
    shown = [names[stop] for stop in on_the_worker["still map"].stops]
    assert len(shown) == 2
    assert shown[0] in ("One, Freedonia", "Two", "Three, Freedonia")
    assert shown[1] == "Fartown, Freedonia"


def test_a_shared_slot_is_captioned_as_its_first_shot(tmp_path, geocoder):
    from immich_memories.generate_film_places import resolve_film_places
    from immich_memories.processing.remote_render_plan import planned_cut

    params, cut = planned_cut(_film(tmp_path))
    ids = [clip.asset.id for clip in params.clips]

    shots = resolve_film_places(params, cut, [ids[:2]]).shots

    assert shots[ids[0]].caption == "Realtown, Freedonia"
    assert shots[ids[1]].caption is None


def test_privacy_mode_sends_no_real_place(tmp_path, geocoder):
    params = _film(tmp_path, privacy_mode=True)

    _, body = round_trip(params, tmp_path)

    sent = json.dumps(body["places"])
    assert not any(name in sent for name in ALL_NAMES)
    assert body["places"]["shots"][params.clips[0].asset.id]["name"]
    assert geocoder == []


def test_the_plan_names_no_geocoder(tmp_path, geocoder):
    params = _film(tmp_path)
    params.config.network.geocoding_url = "http://nominatim.example:8080"

    _, body = round_trip(params, tmp_path)

    assert body["network"] == {"map_tiles": False}


def test_a_request_without_places_is_refused_by_name(tmp_path):
    """An app from before the contract gets the missing field, not a film with wrong names."""
    from fastapi.testclient import TestClient

    from conftest import AUTH, worker_app

    body = render_request_body()
    del body["places"]

    class Renderer:
        def health(self):
            return {"ready": True}

    with TestClient(worker_app(tmp_path, Renderer())) as client:
        answer = client.post("/jobs", json=body, headers=AUTH)

    assert answer.status_code == 422
    assert [row["loc"] for row in answer.json()["detail"]] == [["body", "places"]]


def test_places_must_cover_the_cut():
    from immich_memories_render_worker.admission import EnvelopeDrift, certify_envelope
    from immich_memories_render_worker.models import RenderRequest

    body = render_request_body()
    body["places"]["shots"] = {}

    with pytest.raises(EnvelopeDrift, match="places are another cut's"):
        certify_envelope(RenderRequest.model_validate(body))


def test_no_place_shows_in_what_a_log_or_traceback_prints(tmp_path, geocoder):
    from immich_memories_render_worker.models import RenderRequest

    received, body = round_trip(_film(tmp_path), tmp_path)

    printed = repr(received.film_places) + repr(RenderRequest.model_validate(body).places)
    assert not any(name in printed for name in ALL_NAMES)


def test_the_old_geocoding_setting_is_accepted_with_a_warning(monkeypatch, tmp_path, caplog):
    from immich_memories_render_worker.settings import WorkerSettings

    monkeypatch.setenv("IMMICH_MEMORIES_RENDER_WORKER_GEOCODING_URL", "http://nominatim.lan:8080")
    with caplog.at_level(logging.WARNING):
        WorkerSettings(token="t" * 32, immich_url="http://immich.invalid", directory=tmp_path)

    assert "GEOCODING_URL is deprecated" in caplog.text
    assert "network.geocoding_url" in caplog.text
    assert "nominatim.lan" not in caplog.text


@pytest.mark.integration
def test_the_same_trip_rendered_both_ways_shows_the_same_places(
    tmp_path, geocoder, monkeypatch, caplog
):
    """Both real renders, with the texts read where they are drawn on the frames."""
    from immich_memories_render_worker.models import RenderRequest
    from immich_memories_render_worker.native import NativeRenderer

    from immich_memories.api.immich import SyncImmichClient
    from immich_memories.generate import generate_memory
    from immich_memories.processing import clip_caption, title_divider_planner
    from immich_memories.processing.remote_render_plan import build_render_request

    drawn = []
    real_captions = clip_caption.captions_for_timeline
    planner = title_divider_planner.TitleDividerPlanner
    real_card = planner.make_location_card_clip

    def captions(*args, **kwargs):
        texts = real_captions(*args, **kwargs)
        drawn.append([(text.place, text.date) for text in texts])
        return texts

    def card(self, name, *args, **kwargs):
        drawn.append(name)
        return real_card(self, name, *args, **kwargs)

    # WHY: spies on the last step before the pixels; both renders run them for real.
    for module in _users_of(real_captions):
        monkeypatch.setattr(module, "captions_for_timeline", captions)
    monkeypatch.setattr(planner, "make_location_card_clip", card)

    ids = [str(uuid4()) for _ in range(4)]
    metadata = {asset_id: _immich_asset(asset_id, index) for index, asset_id in enumerate(ids)}
    source = _source_clip(tmp_path / "source.mp4")
    server, thread = _serve(dict.fromkeys(ids, source), [], metadata)
    try:
        params = _film(tmp_path, metadata=list(metadata.values()), memory_type="trip")
        params.config.title_screens.enabled = True
        params.config.immich.url = f"http://127.0.0.1:{server.server_port}"
        params.config.cache.directory = str(tmp_path / "cache")
        params.config.output.directory = str(tmp_path)
        params.no_music = True
        params.target_duration_seconds = 120  # room for the location cards
        params.date_start, params.date_end = date(2026, 1, 1), date(2026, 1, 4)
        params.memory_preset_params = {
            "location_name": "Freedonia",
            "trip_start": params.date_start,
            "trip_end": params.date_end,
        }
        body = build_render_request(params)
        params.editorial_render_timing = body["timing"]  # a saved cut's timing is frozen
        request = RenderRequest.model_validate(body)
        with SyncImmichClient(params.config.immich.url, "test-scoped-key") as client:
            generate_memory(replace(params, client=client))
        in_the_app, drawn[:] = drawn.copy(), []

        job = tmp_path / "job"
        job.mkdir()
        caplog.clear()
        with caplog.at_level(logging.DEBUG):
            NativeRenderer(capabilities=lambda: GPU).render(request, job, lambda *_: None)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

    assert drawn == in_the_app
    assert "Hamlet" in drawn, drawn
    # The opening title names the country, so no caption repeats it.
    assert [place for place, _ in drawn[-1] if place] == ["Realtown", "Hamlet", "Fartown"]
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "Location card" in logged
    assert [line for line in logged.splitlines() if any(n in line for n in ALL_NAMES)] == []


def _users_of(function):
    import sys

    return [
        module
        for name, module in list(sys.modules.items())
        if name.startswith("immich_memories")
        and getattr(module, function.__name__, None) is function
    ]
