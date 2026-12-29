"""Which pictures of a period get a place name: the film's own, and those read or named with them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from immich_memories.analysis.runtime.places_to_name import pictures_to_name
from immich_memories.api.models import ExifInfo
from immich_memories.config.models.automation import TripsConfig
from tests.conftest import make_asset

HOME = (50.0, 4.0)
AWAY = (40.0, 10.0)
NOON = datetime(2030, 5, 1, 12, tzinfo=UTC)
TRIPS = TripsConfig(homebase_latitude=HOME[0], homebase_longitude=HOME[1])


def _picture(name: str, *, days: float = 0, minutes: float = 0, at: tuple[float, float] = HOME):
    asset = make_asset(name, file_created_at=NOON + timedelta(days=days, minutes=minutes))
    asset.exif_info = ExifInfo(latitude=at[0], longitude=at[1], city="Town", country="Country")
    return asset


def _named(film, others, trips=TRIPS) -> set[str]:
    return {asset.id for asset in pictures_to_name(film, others, trips)}


def test_a_film_of_everything_names_everything():
    film = [_picture("a"), _picture("b", days=9)]

    assert _named(film, []) == {"a", "b"}


def test_the_rest_of_the_period_is_left_alone():
    assert _named([_picture("shot")], [_picture("other-day", days=3)]) == {"shot"}


def test_pictures_read_in_the_same_event_are_named_with_it():
    others = [
        _picture("before", minutes=-80),
        _picture("before-that", minutes=-160),
        _picture("evening", minutes=300),
    ]

    assert _named([_picture("shot")], others) == {"shot", "before", "before-that"}


def test_a_trip_is_named_from_all_its_pictures():
    trip = [_picture(f"trip-{day}", days=20 + day, at=AWAY) for day in (0, 1, 3, 4)]
    other_trip = [_picture(f"other-trip-{day}", days=60 + day, at=AWAY) for day in range(4)]
    shot = _picture("shot", days=22, at=AWAY)

    assert _named([shot], [*trip, *other_trip]) == {"shot", *(a.id for a in trip)}


def test_without_a_home_no_trip_is_looked_for():
    trip = [_picture(f"trip-{day}", days=20 + day, at=AWAY) for day in (0, 1, 3, 4)]

    assert _named([_picture("shot", days=22, at=AWAY)], trip, TripsConfig()) == {"shot"}


def test_a_cut_asks_only_for_the_places_it_reads_and_says_how_far_it_is(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from immich_memories.analysis.runtime.composition import (
        EditorialRunContext,
        build_editorial_planner,
    )
    from immich_memories.analysis.runtime.ports import EditorialRuntimePorts
    from immich_memories.analysis.runtime.smart_pipeline import SmartPipeline
    from immich_memories.analysis.sources.pool import EditorialSourcePool
    from immich_memories.cache.thumbnail_cache import ThumbnailCache
    from immich_memories.config.loader import Config
    from immich_memories.operations import cut_progress
    from immich_memories.timeperiod import DateRange
    from tests.test_editorial_rule_reader import _distinct_preview

    asked: list[tuple[float, float]] = []
    told: list[tuple[int | None, int | None]] = []

    def answer(latitude: float, longitude: float) -> dict[str, str]:
        asked.append((latitude, longitude))
        return {"city": f"Town {latitude:.1f}", "country": "Country"}

    def tell(update: cut_progress.StageUpdate) -> None:
        if update.label == "cut.places":
            told.append((update.done, update.total))

    # WHY: the fake stands in for Nominatim, the one outside host.
    monkeypatch.setattr(
        "immich_memories.analysis.places.geocoder.nominatim_fetch", lambda *_a, **_k: answer
    )
    monkeypatch.setattr("immich_memories.analysis.places.geocoder.announce_stage", tell)
    film = [
        _picture(f"film-{day}-{n}", days=day, minutes=n * 7, at=(50.0 + day / 10, 4.0))
        for day in (0, 6, 12)
        for n in range(3)
    ]
    for asset in film:
        asset.is_favorite = True
    others = [_picture(f"other-{day}", days=day, at=(60.0 + day, 4.0)) for day in (2, 3, 8, 9)]
    config = Config(
        cache={"directory": str(tmp_path / "cache")}, analysis={"min_source_short_side": 0}
    )
    config.editorial.preparation.tier = "metadata_only"
    config.network.geocoding = True
    planner = build_editorial_planner(
        source_pool=EditorialSourcePool(tuple(film), context=tuple(others)),
        client=SimpleNamespace(get_asset_faces=lambda _asset_id: []),
        config=config,
        thumbnail_cache=ThumbnailCache(tmp_path / "thumbnails"),
        context=EditorialRunContext(
            "rules",
            "May",
            "monthly_highlights",
            (DateRange(NOON - timedelta(days=1), NOON + timedelta(days=20)),),
            60,
            tmp_path / "artifacts",
        ),
        ports=EditorialRuntimePorts(
            load_people=lambda: {}, fetch_preview=lambda _client, key: _distinct_preview(key)
        ),
    )

    _, result = SmartPipeline(planner=planner).run_editorial_source(film)

    assert sorted(asked) == [(50.0, 4.0), (50.6, 4.0), (51.2, 4.0)]
    assert told == [(1, 3), (2, 3), (3, 3)]
    shown = {clip.asset.exif_info.place_name for clip in result.selected_clips}
    assert shown
    assert shown <= {"Town 50.0", "Town 50.6", "Town 51.2"}
