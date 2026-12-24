"""An album whose pictures are a trip by the app's own rules is filmed as one."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from immich_memories.analysis.film.intent import build_editorial_intent
from immich_memories.analysis.places.trip_detection import DetectedTrip
from immich_memories.analysis.sources.album_trip import album_trip, album_trip_span, same_journey
from immich_memories.api.models import Asset, AssetType, ExifInfo
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams, build_memory_key
from immich_memories.generate_privacy import anonymize_clips_for_privacy, home_of_preset
from immich_memories.generate_settings import build_title_settings
from immich_memories.operations.shown_film_name import shown_film_name
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.title_divider_planner import clip_route_stop
from immich_memories.titles.title_source import TitleSource, override_source
from tests.test_album_generation import _run_album

HOME = (10.0, 10.0)
AWAY = (14.0, 14.0)
START = date(2031, 3, 1)


def _picture(name: str, day: date, where: tuple[float, float] | None, hour: int = 12) -> Asset:
    taken = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    exif = (
        ExifInfo(latitude=where[0], longitude=where[1], city="Upper Ford", country="Nowhere")
        if where
        else None
    )
    return Asset(
        id=name,
        type=AssetType.IMAGE,
        fileCreatedAt=taken,
        fileModifiedAt=taken,
        updatedAt=taken,
        exifInfo=exif,
        width=1920,
        height=1080,
    )


def _days(first: date, days: int, where: tuple[float, float] | None, each: int = 1) -> list[Asset]:
    return [
        _picture(f"{first}-{day}-{n}-{where is None}", first + timedelta(days=day), where, 8 + n)
        for day in range(days)
        for n in range(each)
    ]


def _config(home: tuple[float, float] = HOME) -> Config:
    return Config(trips={"homebase_latitude": home[0], "homebase_longitude": home[1]})


def _trip(assets: list[Asset], config: Config | None = None) -> DetectedTrip | None:
    return album_trip(assets, (config or _config()).trips)


def test_nine_days_away_are_a_trip_named_from_the_pictures():
    trip = _trip(_days(START, 9, AWAY, each=3))

    assert trip is not None
    assert (trip.start_date, trip.end_date) == (START, START + timedelta(days=8))
    assert "Upper Ford" in trip.location_name


def test_pictures_somebody_sent_without_a_position_belong_to_the_days_away():
    assert _trip(_days(START, 9, AWAY) + _days(START, 9, None, each=2)) is not None


@pytest.mark.parametrize(("from_home", "is_trip"), [(3, True), (4, False)])
def test_a_trip_holds_at_least_85_percent_of_its_album(from_home, is_trip):
    """17 of 20 pictures are 85%; 17 of 21 are not, and the album stays an album."""
    away = _days(START, 9, AWAY) + _days(START, 8, None)
    home = _days(START - timedelta(days=5), from_home, HOME)

    assert (_trip(away + home) is not None) is is_trip


def test_a_picture_from_home_during_the_trip_is_not_the_trips():
    """Somebody who stayed behind put theirs in: they count against it like any other."""
    assert _trip(_days(START, 9, AWAY) + _days(START, 9, HOME)) is None


@pytest.mark.parametrize(
    "assets",
    [
        pytest.param(_days(START, 1, HOME, each=10), id="a birthday at home"),
        pytest.param(_days(START, 1, AWAY, each=10), id="a day out"),
        pytest.param(
            _days(START, 5, AWAY) + _days(START + timedelta(days=30), 5, (4.0, 4.0)),
            id="two trips",
        ),
        pytest.param(
            [_picture(f"y{y}", date(2020 + y, 5, 1), AWAY) for y in range(9)], id="over the years"
        ),
        pytest.param([], id="empty"),
    ],
)
def test_what_is_no_trip_stays_an_album(assets):
    assert _trip(assets) is None


def test_without_a_home_base_no_album_is_a_trip():
    assert _trip(_days(START, 9, AWAY), _config((0.0, 0.0))) is None


def test_the_span_is_found_without_a_name():
    span = album_trip_span(_days(START, 9, AWAY), _config().trips)

    assert span == (START, START + timedelta(days=8))


def test_one_journey_told_twice_shares_half_of_the_longer_one():
    def span(first: int, last: int):
        return START + timedelta(days=first), START + timedelta(days=last)

    assert same_journey(span(0, 8), span(-1, 7))
    assert same_journey(span(0, 9), span(0, 4))
    assert not same_journey(span(0, 9), span(0, 3))
    assert not same_journey(span(0, 8), span(9, 12))


# ── what the film is asked for ──────────────────────────────────────────────


def test_a_trip_album_is_filmed_as_a_trip_over_every_picture_of_the_album(monkeypatch, capsys):
    pictures = [
        _picture("packing", START - timedelta(days=1), HOME),
        *_days(START, 9, AWAY, each=2),
        _picture("back", START + timedelta(days=9), HOME),
    ]

    asked = _run_album(monkeypatch, [], pictures, config=_config())

    assert asked["memory_type"] == "trip"
    assert {a.id for a in asked["photo_assets"]} == {a.id for a in pictures}
    # The album keeps its name, its file name and the window its key is built from.
    assert asked["title_override"] == "Trip 2025"
    assert asked["output_path"] == Path("/out/album_trip_2025.mp4")
    assert asked["date_range"].start == pictures[0].file_created_at
    assert asked["date_range"].end == pictures[-1].file_created_at
    preset = asked["memory_preset_params"]
    assert preset["album_id"] == "a-1"
    assert (preset["trip_start"], preset["trip_end"]) == (START, START + timedelta(days=8))
    assert (preset["home_lat"], preset["home_lon"], preset["home_radius_km"]) == (*HOME, 50.0)
    assert "This album is a trip" in capsys.readouterr().out


def test_an_album_with_a_written_subject_is_about_that_subject(monkeypatch):
    asked = _run_album(
        monkeypatch, [], _days(START, 9, AWAY), config=_config(), subject="bread along the road"
    )

    assert asked["memory_type"] == "album"


# ── the map, the cards and the title ────────────────────────────────────────


def _clip(name: str, where: tuple[float, float], town: str) -> AssemblyClip:
    return AssemblyClip(
        path=Path(f"/{name}.mp4"),
        duration=4.0,
        asset_id=name,
        latitude=where[0],
        longitude=where[1],
        location_name=town,
    )


def _params(**overrides) -> GenerationParams:
    config = _config()
    config.network.map_tiles = True
    return GenerationParams(
        clips=[],
        output_path=Path("/film.mp4"),
        config=config,
        memory_type="trip",
        date_start=START,
        date_end=START + timedelta(days=9),
        title="Our album",
        title_source="album",
        memory_preset_params={
            "album_id": "a-1",
            "album_name": "Our album",
            "location_name": "Nowhere",
            "trip_start": START,
            "trip_end": START + timedelta(days=8),
            "home_lat": HOME[0],
            "home_lon": HOME[1],
            "home_radius_km": 50.0,
        },
        **overrides,
    )


CLIPS = [
    _clip("packing", HOME, "Home Town"),
    _clip("away", AWAY, "Upper Ford"),
    _clip("back", HOME, "Home Town"),
]


def test_the_opening_map_goes_to_the_trips_stops_and_never_to_home():
    params = _params()

    titles = build_title_settings(params, params.config, CLIPS)

    assert titles is not None
    assert titles.trip_locations == [AWAY]
    assert titles.trip_location_names == ["Upper Ford"]
    assert titles.trip_title_text == "Our album"


def test_a_picture_from_home_is_nowhere_on_the_route_of_the_cards():
    home = home_of_preset(_params().memory_preset_params)

    stops = [clip_route_stop(clip, home) for clip in CLIPS]

    assert [stop.lat for stop in stops] == [None, AWAY[0], None]


def test_a_trip_film_without_pictures_from_home_reads_every_position():
    assert home_of_preset({"home_lat": HOME[0], "home_lon": HOME[1]}) is None
    assert clip_route_stop(CLIPS[0], None).lat == HOME[0]


def test_privacy_mode_moves_the_trip_and_drops_the_position_of_home():
    moved = anonymize_clips_for_privacy(CLIPS, home_of_preset(_params().memory_preset_params))

    assert moved[0].latitude is None
    assert moved[2].longitude is None
    assert moved[1].latitude not in (None, AWAY[0])


# ── its identity ────────────────────────────────────────────────────────────


def test_the_memory_keeps_the_albums_key():
    assert build_memory_key(_params()) == "album:2031-03-01:2031-03-10:"


def test_the_title_is_the_albums():
    source = override_source("Our album", "trip", {"album_name": "Our album"})

    assert source is TitleSource.ALBUM


def test_the_name_shown_keeps_the_albums_and_says_trip():
    shown = shown_film_name(
        "album_our_album.mp4", memory_type="trip", type_label="Voyage", people=None, locale="fr"
    )

    assert shown == "Voyage our album.mp4"


def test_the_editor_reads_the_albums_title_beside_the_trips_brief(tmp_path):
    from dataclasses import replace

    from immich_memories.analysis.structure.record import contract_texts
    from tests.test_editorial_story_first_planner import make_source

    case = replace(make_source(tmp_path).case, product="trip", album_ref="a-1", label="Our album")
    contract, *_ = contract_texts(
        case, build_editorial_intent("trip", case.ranges, brief=case.brief)
    )

    assert '"Our album"' in contract
    assert "the trip as a journey" in contract
