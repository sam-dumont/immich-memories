"""A film run finds its tracks by itself, says so in counts, and never fails over one."""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from immich_memories.api.models import (
    Asset,
    AssetType,
    ExifInfo,
    MetadataSearchResult,
    Person,
)
from immich_memories.cli import tracks_cmd
from immich_memories.config.loader import Config
from immich_memories.tracking import timing
from immich_memories.tracks import film as film_module
from immich_memories.tracks import library as library_module
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import TrackTally
from immich_memories.tracks.routes import ROUTES_FILE, Role
from immich_memories.tracks.saved_routes import load_film_routes
from tests.tracks.outings import DAY, OFFICIAL, days, keep, out, photos, taken_by

READS_CAPTIONS = film_module._captions


@pytest.fixture
def tracks(tmp_path, monkeypatch) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    # WHY: the real folder is in the home of whoever runs the tests.
    monkeypatch.setattr(library_module, "track_library", lambda: library)
    monkeypatch.setattr(film_module, "track_library", lambda: library)
    # WHY: captions and the people registry live in the store, which these runs don't have.
    monkeypatch.setattr(film_module, "_captions", lambda *_: {})
    return library


def picture(asset_id, taken, *, position=None, camera="Phone 1", people=()) -> Asset:
    latitude, longitude = position or (None, None)
    return Asset(
        id=asset_id,
        type=AssetType.IMAGE,
        fileCreatedAt=taken,
        fileModifiedAt=taken,
        updatedAt=taken,
        exifInfo=ExifInfo(latitude=latitude, longitude=longitude, model=camera),
        people=[Person(id="p1", name=name) for name in people],
    )


def assets(fixes, count: int, **more) -> list[Asset]:
    return [
        picture(
            fix.asset_id,
            datetime.fromtimestamp(fix.taken, tz=UTC),
            position=fix.position,
            **more,
        )
        for fix in photos(fixes, count)
    ]


class Library:
    """Immich, as far as its pictures around a film go: how many days each camera was used on."""

    def __init__(self, days: dict[str, int]) -> None:
        self.days = days
        self.asked: list[dict] = []

    def search_places(self, name: str) -> list:
        return []

    def search_metadata(self, **asked) -> MetadataSearchResult:
        self.asked.append(asked)
        found = taken_by(self.days) if "taken_before" in asked else []
        return MetadataSearchResult(
            assets={"items": [a.model_dump(by_alias=True) for a in found], "nextPage": None}
        )


def say(
    pictures,
    attempt_dir=None,
    *,
    subjects=("Somebody",),
    client=None,
    shown=(),
    kind="day",
    span=DAY,
):
    tracks_cmd.say_film_tracks(
        Config(),
        (pictures, None),
        frozenset(shown),
        attempt_dir,
        span=span,
        windows=None,
        memory_type=kind,
        subjects=subjects,
        client=client,
    )


@pytest.mark.feature("tracks.match")
def test_a_run_matches_its_tracks_and_reports_counts_only(tracks, tmp_path, capsys):
    walk = out(25)
    keep(tracks, "Secret loop", walk)
    (tracks.folder / "broken.gpx").write_text("hello")

    with timing.collecting() as collected:
        say(assets(walk, 30), tmp_path / "cut")

    counts = collected.diagnostics["tracks"]
    assert (counts["found"], counts["used"], counts["unreadable"]) == (1, 1, 1)
    assert counts["role"] == "single_outing"
    said = json.dumps(counts) + capsys.readouterr().out
    assert "Track files: 1 from this period, 1 matched to the film" in said
    assert not any(secret in said for secret in ("Secret", "broken", "-30.", "-29.", "2024"))
    assert (tmp_path / "cut" / ROUTES_FILE).stat().st_mode & 0o077 == 0


def test_a_trip_film_knows_that_it_is_one(tracks, tmp_path):
    walk = [out(18, day=day, at_km=18 * (day - 1)) for day in (1, 2, 3)]
    for number, fixes in enumerate(walk):
        keep(tracks, str(number), fixes)
    taken = [asset for fixes in walk for asset in assets(fixes, 5)]

    say(taken, tmp_path / "cut", kind="trip", span=days(3))

    routes = load_film_routes(tmp_path / "cut", tracks)
    assert (routes.role, len(routes.days)) == (Role.CENTRE, 3)


def test_the_captions_of_prepared_pictures_are_read(tracks, tmp_path, monkeypatch):
    run = out(21.1, kmh=10)
    keep(tracks, "event", run, "running")
    asked = []

    # WHY: the prepared captions are in the store.
    def prepared(_config, asset_ids):
        asked.extend(asset_ids)
        return dict.fromkeys(asset_ids, "Runners with race numbers at a finish line")

    monkeypatch.setattr(
        "immich_memories.analysis.preparation.prepared_captions.prepared_captions", prepared
    )
    monkeypatch.setattr(film_module, "_captions", READS_CAPTIONS)
    taken = assets(run, 12)

    say(taken, tmp_path / "cut")

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.event is not None and set(asked) == {asset.id for asset in taken}


def test_a_day_is_the_one_on_the_clock_of_the_camera(tracks, tmp_path):
    """23:00 UTC on the last of May, eight hours further east, is the first of June."""
    early = out(25, day=0, hour=15)
    keep(tracks, "early", early)
    zone = timezone(timedelta(hours=8))
    taken = [
        picture(fix.asset_id, datetime.fromtimestamp(fix.taken, tz=zone), position=fix.position)
        for fix in photos(early, 30)
    ]

    say(taken, tmp_path / "cut")

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.day == date(2024, 6, 1)


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
def test_a_folder_the_app_may_not_open_never_stops_a_film(tracks):
    keep(tracks, "day", out(25))
    tracks.folder.chmod(0)
    try:
        say(assets(out(25), 30))
    finally:
        tracks.folder.chmod(0o700)


def test_an_event_is_found_by_the_cameras_of_the_library_and_the_films_person(tracks, tmp_path):
    run = out(21.1, kmh=10)
    keep(tracks, "event", run, "running")
    official = assets(run, 12, camera=OFFICIAL, people=["Some  Body"])
    client = Library({"Phone 1": 90})

    say(official, tmp_path / "cut", subjects=["some body"], client=client, shown=[official[4].id])

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.event is not None
    assert [picture.asset_id for picture in day.pictures] == [official[4].id]
    # What is around the film is enough for every camera on it, however many there are.
    assert client.asked == [
        {"taken_before": datetime(2024, 5, 31, 23, 59, 59, 999999), "size": 1000},
        {"taken_after": datetime(2024, 6, 2), "size": 1000, "oldest_first": True},
    ]


def test_a_camera_of_many_days_is_the_households(tracks, tmp_path):
    run = out(21.1, kmh=10)
    keep(tracks, "run", run, "running")
    mine = assets(run, 30, people=["Somebody"])
    client = Library({"Phone 1": 90})

    say(mine, tmp_path / "cut", client=client)

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.event is None


def test_a_film_that_names_nobody_is_about_the_librarys_owner(tracks, tmp_path, monkeypatch):
    registry = {
        "owner": {"person_id": "p1", "name": "Somebody"},
        "people": [{"name": "Somebody", "ids": ["p1"]}],
    }
    # WHY: the registry is in the store.
    monkeypatch.setattr("immich_memories.people.companion.load_document", lambda: registry)
    run = out(21.1, kmh=10)
    keep(tracks, "event", run, "running")

    say(
        assets(run, 12, camera=OFFICIAL, people=["Somebody"]),
        tmp_path / "cut",
        subjects=(),
        client=Library({"Phone 1": 90}),
    )

    assert load_film_routes(tmp_path / "cut", tracks).days[0].event is not None


def test_without_track_files_a_run_says_nothing(tracks, tmp_path, capsys):
    with timing.collecting() as collected:
        say(assets(out(25), 30), tmp_path / "cut")

    assert capsys.readouterr().out == ""
    assert "tracks" not in collected.diagnostics
    assert not (tmp_path / "cut").exists()


def test_what_a_film_could_not_use_is_said_even_when_it_found_nothing(tracks, tmp_path, capsys):
    mount = tmp_path / "mount"
    mount.mkdir()
    keep(tracks, "old", out(10, day=3))
    (mount / "gone.gpx").write_bytes((tracks.folder / "old.gpx").read_bytes())
    TrackLibrary(tracks.folder, [mount]).scan()
    shutil.rmtree(mount)
    also = TrackLibrary(tracks.folder, [mount])

    tally = film_module.find_film_tracks(
        Config(),
        [],
        windows=(),
        memory_type=None,
        subjects=(),
        shown=(),
        client=None,
        attempt_dir=None,
        library=also,
    )

    assert (tally.files, tally.away) == (1, 1)
    assert "1 not used: their folder is not there now" in film_module.tally_sentence(tally)


@pytest.mark.parametrize("fault", [OSError("/secret/path"), sa.exc.OperationalError("", {}, None)])
def test_a_scan_that_fails_costs_no_recording_already_known(tracks, monkeypatch, caplog, fault):
    """A full disk or a locked store: a warning of the run, and the film goes on."""
    keep(tracks, "ride", out(10))
    tracks.refresh()

    def failing(*_, **__):
        raise fault

    monkeypatch.setattr(TrackLibrary, "scan", failing)

    assert len(tracks.refresh().tracks) == 1
    assert f"New track files were not looked for: {type(fault).__name__}" in caplog.text
    assert "secret" not in caplog.text


def test_pictures_nobody_prepared_are_said_to_be_unknown(tracks, capsys):
    run = out(21.1, kmh=10)
    keep(tracks, "run", run, "running")

    say(assets(run, 30))

    assert "1 may be an event: the photos are not prepared" in " ".join(
        capsys.readouterr().out.split()
    )


def test_whatever_goes_wrong_the_film_is_made_and_no_path_is_logged(tracks, monkeypatch, caplog):
    keep(tracks, "day", out(25))

    def broken(*args, **kwargs):
        raise OSError("/private/family/Secret loop.gpx at -30.1, -20.2")

    monkeypatch.setattr(film_module, "match_tracks", broken)
    with caplog.at_level(logging.DEBUG), timing.collecting() as collected:
        say(assets(out(25), 30))

    assert collected.diagnostics["tracks"] == {"failed": "OSError"}
    assert "OSError" in caplog.text
    assert "Secret" not in caplog.text and "-30.1" not in caplog.text


def test_the_line_says_what_else_a_reader_should_know():
    tally = TrackTally(found=3, used=1, clock_corrected=1, event_unknown=1, not_read=2, waiting=3)

    said = film_module.tally_sentence(tally)

    assert "1 recorded on another clock than the pictures" in said
    assert "1 may be an event: the photos are not prepared" in said
    assert "2 not read: too many files" in said
    assert "3 not read yet: `tracks scan` reads them all" in said


@pytest.mark.parametrize(
    ("zone", "known"), [("UTC+2", True), ("Europe/Paris", True), ("UTC", False), (None, False)]
)
def test_the_zone_immich_gives_says_whether_a_moment_is_known(zone, known):
    asset = picture("clip", datetime(2024, 6, 1, 7, tzinfo=UTC))
    told = Asset.model_validate(
        asset.model_dump(by_alias=True, mode="json") | {"exifInfo": {"timeZone": zone}}
    )
    assert film_module._fix(told, lambda _: False).zoned is known


@pytest.mark.parametrize("sport", ["hiking", "cycling", "running"])
def test_a_date_without_a_catalogue_row_keeps_only_the_outing(tracks, sport):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import LAT, LON, START

    route = loop(24, kmh=5)
    keep(tracks, "outing", route, sport)
    along = assets(route, 18)
    during = START + timedelta(hours=1)
    unplaced = picture("unplaced", during)
    elsewhere = picture("star", during, position=(LAT + 1, LON), camera="Phone 2")
    elsewhere.is_favorite = True
    before = picture("before", START - timedelta(minutes=1))
    after = picture("after", route[-1].time + timedelta(minutes=1))
    videos, photos, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[before, after],
        photo_assets=[*along, unplaced, elsewhere],
        config=Config(),
    )

    assert videos == []
    assert photos == [*along, unplaced]
    assert params["occasion"]["kind"] == "outing"
    assert params["window"] == (START, route[-1].time)


def test_an_outing_keeps_its_start_finish_and_pictures_on_a_different_clock(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.synthetic import LON, START, north

    route = out(30)
    keep(tracks, "outing", route)
    along = assets(route, 24)
    end = route[-1].time
    ready = picture("ready", START - timedelta(minutes=35), position=(north(-400), LON))
    finish = picture("finish", end + timedelta(seconds=20), position=(north(30070), LON))
    finish.type = AssetType.VIDEO
    medal = picture("medal", end + timedelta(minutes=18), position=(north(30300), LON))
    export = picture("export", end + timedelta(hours=2), position=(north(12000), LON), camera=None)
    home = picture("home", START + timedelta(hours=1), position=(north(-10000), LON))
    home.is_favorite = True
    after = picture("elsewhere", medal.file_created_at, position=(north(-10000), LON))

    videos, photos, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[finish],
        photo_assets=[ready, *along, home, medal, after, export],
        config=Config(),
    )

    assert videos == [finish]
    assert photos == [ready, *along, medal, export]
    assert params["window"] == (ready.file_created_at, export.file_created_at)


def test_a_scan_uses_the_corrected_clock_and_keeps_other_days_out(tracks):
    from tests.tracks.synthetic import LON, START, north

    route = out(25)
    keep(tracks, "walk", route)
    along = assets(out(25, hour=2), 24)
    finish = route[-1].time + timedelta(hours=2)
    medal = picture("medal", finish + timedelta(minutes=12), position=(north(25350), LON))
    tomorrow = picture("tomorrow", START + timedelta(days=1), position=(north(5000), LON))
    early = picture("early", START - timedelta(minutes=30), position=(north(-350), LON))
    found = film_module.RecordedOutings(tracks).in_year(
        START.year, [early, *along, medal, tomorrow], {}
    )

    outing = found[START.date()]
    assert outing.window == (START + timedelta(hours=2), medal.file_created_at)
    assert outing.members == {asset.id for asset in [*along, medal]}


@pytest.mark.parametrize(
    ("sport", "label"),
    [
        ("cycling", "Sortie à vélo"),
        ("running", "Course à pied"),
        ("hiking", "Randonnée"),
        ("walking", "Balade"),
        ("alpine_skiing", "Ski"),
        ("horseback_riding", "Sortie"),
    ],
)
def test_a_recorded_outing_takes_its_activity_and_the_place_the_cut_shows(tracks, sport, label):
    from types import SimpleNamespace

    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from immich_memories.titles.film_title import resolve_film_title
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import START

    route = loop(24, kmh=15)
    keep(tracks, "morning", route, sport)
    along = assets(route, 18)
    for picture in along:
        picture.exif_info.city = "Hillford"
    along[0].exif_info.city = "Eastmere"
    config = Config(title_screens={"locale": "fr"})
    _, photos, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[],
        photo_assets=along,
        config=config,
    )
    title, subtitle, _ = resolve_film_title(
        enabled=False,
        title_override=None,
        clips=[SimpleNamespace(asset=p) for p in photos],
        config=config,
        memory_type="special_day",
        date_range=DAY,
        person_names=[],
        memory_preset_params=params,
    )
    assert (title, subtitle) == (f"{label} · Hillford", None)


@pytest.mark.parametrize(
    ("finish", "start", "place"),
    [
        ("Hillford", "Eastmere", "Hillford"),
        (None, "Eastmere", "Eastmere"),
        (None, None, None),
    ],
)
def test_an_outing_uses_its_finish_then_its_start_even_when_the_cut_opens_in_the_middle(
    finish, start, place
):
    from types import SimpleNamespace

    from immich_memories.i18n import written_day
    from immich_memories.titles.film_title import resolve_film_title

    photos = [picture(str(n), DAY.start + timedelta(minutes=n)) for n in range(5)]
    for photo, town in zip(photos, (start, "Midway", "Midway", "Midway", finish), strict=True):
        photo.exif_info.city = town
    title, subtitle, _ = resolve_film_title(
        enabled=False,
        title_override=None,
        clips=[SimpleNamespace(asset=photos[n]) for n in (1, 0, 4, 2, 3)],
        config=Config(title_screens={"locale": "en"}),
        memory_type="special_day",
        date_range=DAY,
        person_names=[],
        memory_preset_params={
            "day": DAY.start.date(),
            "occasion": {"kind": "outing"},
            "outing_activity": "ride",
        },
    )
    expected = place or written_day(DAY.start.date(), "en", year=True)
    assert (title, subtitle) == (f"Bike ride · {expected}", None)


def test_the_catalogues_date_gives_way_to_a_run_but_a_name_stands():
    from immich_memories.i18n import written_day
    from immich_memories.titles.film_title import resolve_film_title

    day = DAY.start.date()
    scanned = written_day(day, "en", year=True)
    params = {
        "day": day,
        "occasion": {"kind": "outing"},
        "outing_activity": "run",
        "title": scanned,
        "title_locale": "en",
    }
    options = {
        "enabled": False,
        "clips": [],
        "config": Config(title_screens={"locale": "en"}),
        "memory_type": "special_day",
        "date_range": DAY,
        "person_names": [],
        "memory_preset_params": params,
    }
    assert resolve_film_title(title_override=scanned, **options)[:2] == (f"Run · {scanned}", None)
    assert resolve_film_title(title_override="My day", **options)[0] == "My day"
    event = "Spring Cup"
    assert resolve_film_title(title_override=scanned, event=lambda: event, **options)[0] == event
    params["title"] = "First finish"
    assert resolve_film_title(title_override=params["title"], **options)[0] == "First finish"


def test_a_private_outing_never_asks_for_its_event_or_names_its_town():
    from types import SimpleNamespace

    from immich_memories.i18n import written_day
    from immich_memories.titles.film_title import resolve_film_title

    photo = picture("finish", DAY.start)
    photo.exif_info.city = "Hillford"
    title, subtitle, _ = resolve_film_title(
        enabled=True,
        title_override="Hillford Run",
        subtitle_override="Hillford",
        clips=[SimpleNamespace(asset=photo)],
        config=Config(title_screens={"locale": "en"}),
        memory_type="special_day",
        date_range=DAY,
        person_names=[],
        memory_preset_params={
            "day": DAY.start.date(),
            "occasion": {"kind": "outing"},
            "outing_activity": "run",
            "title": "Hillford Run",
            "subtitle": "Hillford",
        },
        privacy_mode=True,
        event=lambda: pytest.fail("A private outing must never ask for its event"),
    )
    assert (title, subtitle) == (f"Run · {written_day(DAY.start.date(), 'en', year=True)}", None)


def test_an_outing_without_a_row_takes_the_same_title_as_a_scan():
    from immich_memories.i18n import written_day
    from immich_memories.titles.film_title import TitleSource, resolve_film_title

    day = DAY.start.date()
    run = {
        "enabled": True,
        "clips": [],
        "config": Config(title_screens={"locale": "fr"}),
        "memory_type": "special_day",
        "date_range": DAY,
        "person_names": [],
        "memory_preset_params": {"day": day, "occasion": {"kind": "outing"}},
    }
    title, _, source = resolve_film_title(title_override=None, **run)
    assert (title, source) == (written_day(day, "fr", year=True), TitleSource.OCCASION)
    assert resolve_film_title(title_override=None, event=lambda: "Race", **run)[0] == "Race"
    assert resolve_film_title(title_override="Mine", event=lambda: "Race", **run)[0] == "Mine"


def test_an_unrecorded_day_keeps_both_phones(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.synthetic import LAT, LON, START

    left = picture("left", START, position=(LAT, LON))
    right = picture("right", START, position=(LAT + 1, LON), camera="Phone 2")
    given = resolve_special_day(START.date(), "special_day")
    assert special_day_sources(
        memory_type="special_day",
        memory_preset_params=given,
        assets=[],
        photo_assets=[left, right],
        config=Config(),
    ) == ([], [left, right], given)


@pytest.mark.parametrize(
    ("sport", "km", "minutes", "count", "other", "history", "activity"),
    [
        ("cycling", 70, 210, 62, 35, False, "ride"),
        ("running", 10, 45, 39, 8, True, "run"),
        ("running", 10, 45, 39, 8, False, "run"),
        ("cycling", 45, 80, 39, 8, False, "ride"),
        ("cycling", 0.4, 5, 19, 1, True, None),
        ("cycling", 0.4, 5, 19, 1, False, None),
        ("running", 5, 25, 39, 8, True, None),
        ("walking", 4, 60, 39, 8, False, "walk"),
        ("cycling", 9, 20, 39, 8, False, None),
        ("cycling", 70, 210, 35, 35, False, None),
    ],
)
def test_an_asked_day_without_race_words(
    tracks, monkeypatch, sport, km, minutes, count, other, history, activity
):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day

    route = out(km, kmh=60 * km / minutes)
    keep(tracks, "outing", route, sport)
    if history:
        for day in range(2, 10):
            keep(tracks, f"ride-{day}", out(75, day=day, kmh=25), "cycling")
        for day, length in enumerate((5, 7, 9, 12), 10):
            keep(tracks, f"run-{day}", out(length, day=day, kmh=13), "running")
    along = assets(route, count)
    taken = along + assets(out(1, at_km=-40, hour=8), other)
    # WHY: the prepared captions live in the store.
    monkeypatch.setattr(
        film_module, "_captions", lambda _, ids: dict.fromkeys(ids, "A winding road")
    )

    _, selected, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(DAY.start.date(), "special_day"),
        assets=[],
        photo_assets=taken,
        config=Config(),
    )

    assert selected == (along if activity else taken)
    assert params.get("outing_activity") == activity


def test_a_birthday_keeps_the_party_even_after_a_long_ride(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day

    route = out(70, kmh=20)
    keep(tracks, "ride", route, "cycling")
    taken = [*assets(route, 62), picture("cake", route[-1].time + timedelta(hours=4))]
    params = resolve_special_day(DAY.start.date(), "special_day")
    params["occasion"] = {"kind": "birthday"}

    assert special_day_sources(
        memory_type="special_day",
        memory_preset_params=params,
        assets=[],
        photo_assets=taken,
        config=Config(),
    ) == ([], taken, params)


def test_the_yearly_scan_still_requires_a_standout(tracks):
    first = out(70, kmh=20)
    second = out(70, day=2, at_km=100, kmh=20)
    keep(tracks, "first", first, "cycling")
    keep(tracks, "second", second, "cycling")
    taken = assets(first, 62) + assets(out(1, at_km=-40, hour=8), 35) + assets(second, 100)

    found = film_module.RecordedOutings(tracks).in_year(DAY.start.year, taken, {})

    assert set(found) == {second[0].time.date()}


def test_a_short_recording_must_not_take_over_the_day(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.synthetic import LAT, LON, START

    walk = out(2)
    keep(tracks, "walk", walk)
    photos = [
        *assets(walk, 9),
        picture("party", START + timedelta(hours=8), position=(LAT + 1, LON)),
    ]
    _, selected, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[],
        photo_assets=photos,
        config=Config(),
    )
    assert selected == photos
    assert params["window"] is None


@pytest.mark.parametrize(
    ("recorded", "distance", "minimum"), [(True, 100, 50), (False, 100, 50), (False, 6, 5)]
)
def test_a_day_away_keeps_the_visit_without_promoting_a_short_ride(
    tracks, recorded, distance, minimum
):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.synthetic import LAT, LON, START

    visit = out(1, at_km=distance)
    if recorded:
        keep(tracks, "spin", visit, "cycling")
    along = assets(visit, 12)
    last = picture("last", START + timedelta(hours=2), position=(visit[0].lat, LON))
    last.type = AssetType.VIDEO
    home = picture("other-phone", START + timedelta(hours=1), position=(LAT, LON))
    home.is_favorite = True
    later = picture("later", START + timedelta(hours=6), position=(LAT, LON))
    later.type = AssetType.VIDEO
    videos, photos, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[last, later],
        photo_assets=[*along, home],
        config=Config(
            trips={"homebase_latitude": LAT, "homebase_longitude": LON, "min_distance_km": minimum}
        ),
    )

    assert videos == [last]
    assert photos == along
    assert params["occasion"] == {"kind": "event"}
    assert "outing_activity" not in params
    assert params["window"] == (along[0].file_created_at, last.file_created_at)


@pytest.mark.parametrize("home", ["here", "unknown", "catalogued"])
def test_a_dominant_place_alone_does_not_trim_the_day(tracks, home):
    from immich_memories.automation.catalogue import SCOPE_FROM_DATE
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.synthetic import LAT, LON, START

    pictures = assets(out(1, kmh=1), 12)
    pictures.append(picture("later", START + timedelta(hours=6), position=(LAT + 1, LON)))
    params = resolve_special_day(START.date(), "special_day")
    config = Config()
    if home != "unknown":
        config.trips.homebase_latitude = LAT
        config.trips.homebase_longitude = LON
    if home == "catalogued":
        config.trips.homebase_latitude = LAT + 1
        params["window_origin"] = SCOPE_FROM_DATE

    _, selected, kept = special_day_sources(
        memory_type="special_day",
        memory_preset_params=params,
        assets=[],
        photo_assets=pictures,
        config=config,
    )

    assert selected == pictures
    assert kept["window"] is None


def test_a_catalogued_outing_filters_the_other_phone_too(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from tests.tracks.synthetic import LAT, LON, START

    walk = out(20)
    keep(tracks, "walk", walk)
    photos = assets(walk, 18)
    elsewhere = picture("away", START, position=(LAT + 1, LON), camera="Phone 2")
    params = {
        "day": START.date(),
        "window": (START, walk[-1].time),
        "occasion": {"kind": "outing"},
        "title": "Our walk",
    }
    _, selected, narrowed = special_day_sources(
        memory_type="special_day",
        memory_preset_params=params,
        assets=[],
        photo_assets=[*photos, elsewhere],
        config=Config(),
    )
    assert selected == photos
    assert narrowed["title"] == "Our walk"


def test_explicit_includes_survive_narrowing_to_a_recording(tracks):
    from immich_memories.cli._editorial_context import special_day_sources
    from immich_memories.cli.generate_resolution import resolve_special_day
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import LAT, LON, START

    route = loop(24, kmh=5)
    keep(tracks, "outing", route, "cycling")
    along = assets(route, 18)
    at = START + timedelta(hours=1)
    needed = picture("needed", at, position=(LAT + 1, LON), camera="Phone 2")
    other = picture("other", at, position=(LAT + 1, LON), camera="Phone 2")
    video = picture("clip", START - timedelta(minutes=1))
    videos, photos, params = special_day_sources(
        memory_type="special_day",
        memory_preset_params=resolve_special_day(START.date(), "special_day"),
        assets=[video],
        photo_assets=[*along, needed, other],
        config=Config(),
        owner_required_asset_ids=(needed.id, video.id),
    )
    assert params["occasion"]["kind"] == "outing"
    assert videos == [video]
    assert photos == [*along, needed]
