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
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.saved_routes import load_film_routes
from tests.render_workers import with_worker
from tests.tracks.outings import DAY, OFFICIAL, days, keep, out, photos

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
    """Immich, as far as a search by camera goes: how many days each camera was used on."""

    def __init__(self, days: dict[str, int]) -> None:
        self.days = days
        self.pages: list[tuple[str, int]] = []

    def search_metadata(self, *, camera_model, page, size) -> MetadataSearchResult:
        self.pages.append((camera_model, page))
        first = datetime(2020, 1, 1, 12, tzinfo=UTC)
        found = [
            picture(f"{camera_model.replace(' ', '')}-{n}", first + timedelta(days=n))
            for n in range(self.days[camera_model])
        ][(page - 1) * 15 : page * 15]
        more = page + 1 if page * 15 < self.days[camera_model] else None
        return MetadataSearchResult(
            assets={"items": [a.model_dump(by_alias=True) for a in found], "nextPage": more}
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
    client = Library({OFFICIAL: 3})

    say(official, tmp_path / "cut", subjects=["some body"], client=client, shown=[official[4].id])

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.event is not None
    assert [picture.asset_id for picture in day.pictures] == [official[4].id]
    assert client.pages == [(OFFICIAL, 1)]


def test_a_camera_of_many_days_is_the_households(tracks, tmp_path):
    run = out(21.1, kmh=10)
    keep(tracks, "run", run, "running")
    mine = assets(run, 30, people=["Somebody"])
    client = Library({"Phone 1": 90})

    say(mine, tmp_path / "cut", client=client)

    (day,) = load_film_routes(tmp_path / "cut", tracks).days
    assert day.event is None
    # Twenty days are enough to know: the other pages are never asked for.
    assert client.pages == [("Phone 1", 1), ("Phone 1", 2)]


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
        client=Library({OFFICIAL: 1}),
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


def test_the_length_of_a_film_knows_its_longest_outing(tracks):
    ridden = out(30, kmh=15)
    keep(tracks, "ride", ridden, sport="cycling")
    keep(tracks, "short", out(3, day=3))

    outing = film_module.longest_outing(assets(ridden, 5))
    assert outing.sport is SportFamily.RIDE
    [line] = outing.lines
    assert line.metres == pytest.approx(30_000, rel=0.02)
    # Two kilometres to the shop are no outing, and nobody took a picture on another day.
    assert film_module.longest_outing(assets(out(3, day=3), 5)) is None
    assert film_module.longest_outing(assets(out(30, day=5), 5)) is None
    assert film_module.longest_outing([]) is None


@pytest.mark.parametrize(
    ("effects", "worker", "privacy", "maps"),
    [
        (True, False, False, True),
        (False, False, False, False),
        (True, True, False, False),
        (True, False, True, False),
    ],
)
def test_a_film_that_draws_no_maps_leaves_no_time_for_them(tracks, effects, worker, privacy, maps):
    ridden = out(30, kmh=15)
    keep(tracks, "ride", ridden, sport="cycling")
    config = Config()
    config.effects.enabled = effects
    if worker:
        with_worker(config)

    outing = film_module.outing_for_maps(assets(ridden, 5), config, privacy_mode=privacy)

    assert (outing is not None) is maps


def test_the_length_of_a_film_never_fails_over_a_track(tracks, monkeypatch):
    keep(tracks, "ride", out(30, kmh=15), sport="cycling")

    def broken(*_args, **_more):
        raise OSError("/a/private/path")

    monkeypatch.setattr(TrackLibrary, "refresh", broken)

    assert film_module.longest_outing(assets(out(30, kmh=15), 5)) is None
