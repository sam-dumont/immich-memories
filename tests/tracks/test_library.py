"""The folder of track files: found again, read once, kept once, never changed."""

from __future__ import annotations

import gzip
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

from immich_memories.tracks import library as library_module
from immich_memories.tracks.library import (
    INDEX_FILE,
    TrackFolderClosed,
    TrackLibrary,
    TrackLibraryFull,
)
from immich_memories.tracks.reading import TrackKind, TrackProblem, TrackUnreadable
from tests.tracks.synthetic import LAT, LON, START, Fix, fit, gpx, north, ride, tcx


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


@pytest.fixture
def reads(monkeypatch) -> list[int]:
    """How many files were parsed: the index exists to keep this low."""
    counted: list[int] = []
    real = library_module.read_track

    def counting(payload):
        counted.append(len(payload))
        return real(payload)

    monkeypatch.setattr(library_module, "read_track", counting)
    return counted


def test_an_upload_and_a_copied_file_are_the_same_thing(tracks):
    morning, evening = ride(hours=1), ride(start=START + timedelta(hours=8), hours=1)
    added = tracks.add(gpx(morning), "Morning ride.gpx")
    (tracks.folder / "2024").mkdir()
    (tracks.folder / "2024" / "evening.FIT").write_bytes(fit(evening))

    listing = tracks.refresh()

    assert added.new
    assert [t.kind for t in listing.tracks] == [TrackKind.GPX, TrackKind.FIT]
    assert (tracks.folder / added.track.name).read_bytes() == gpx(morning)
    assert added.track.name.startswith("Morning-ride-")


def test_a_file_is_read_once_until_it_changes(tracks, reads):
    path = tracks.folder / "ride.gpx"
    path.write_bytes(gpx(ride(hours=1)))
    first = tracks.refresh()
    assert TrackLibrary(tracks.folder).refresh() == first
    assert len(reads) == 1

    path.write_bytes(gpx(ride(hours=2)))
    assert tracks.refresh().tracks[0].spans[0].seconds == 7200
    assert len(reads) == 2

    path.unlink()
    assert tracks.refresh().files == 0


@pytest.mark.parametrize("index", ["", "{", '{"version": 99}', '{"version": 1, "files": [{}]}'])
def test_a_broken_index_is_rebuilt(tracks, index):
    (tracks.folder / "ride.gpx").write_bytes(gpx(ride(hours=1)))
    (tracks.folder / INDEX_FILE).write_text(index)

    assert len(tracks.refresh().tracks) == 1
    assert json.loads((tracks.folder / INDEX_FILE).read_text())["files"]


def test_the_index_knows_an_outing_by_three_rounded_places(tracks):
    out = ride(hours=1)
    back = [
        Fix(out[-1].time + timedelta(seconds=30 * i), f.lat, f.lon) for i, f in enumerate(out[::-1])
    ]
    tracks.add(gpx(out + back[1:]), "ride.gpx")
    tracks.refresh()

    span = TrackLibrary(tracks.folder).refresh().tracks[0].spans[0]
    assert span.origin == span.finish == (LAT, LON)
    assert span.farthest == (round(north(20_000), 3), LON)
    assert (tracks.folder / INDEX_FILE).stat().st_mode & 0o077 == 0
    assert "-29." not in repr(span) and "-30." not in repr(span)


def test_the_index_keeps_what_was_climbed_or_that_nobody_knows(tracks, reads):
    flat = [Fix(f.time, f.lat, f.lon, 120.0) for f in ride(hours=1)]
    lost = [
        Fix(f.time, f.lat, f.lon, 9.0 * (i * i % 11)) for i, f in enumerate(ride(hours=3, every=10))
    ]
    for name, payload in (("said", fit(flat, climb=640)), ("counted", gpx(ride(hours=2)))):
        (tracks.folder / name).with_suffix(f".{'fit' if name == 'said' else 'gpx'}").write_bytes(
            payload
        )
    (tracks.folder / "unknown.gpx").write_bytes(gpx(lost))
    first = {track.name: track.spans[0].climb for track in tracks.refresh().tracks}

    again = {
        track.name: track.spans[0].climb for track in TrackLibrary(tracks.folder).refresh().tracks
    }

    assert len(reads) == 3
    assert again == first
    assert (first["said.fit"], first["unknown.gpx"]) == (640, None)
    assert first["counted.gpx"] == pytest.approx(20, abs=2)


def test_a_first_read_that_is_stopped_goes_on_where_it_was(tracks, reads, monkeypatch):
    for number in range(4):
        (tracks.folder / f"{number}.gpx").write_bytes(gpx(ride(hours=1, lon=LON + number)))
    monkeypatch.setattr(library_module, "_SAVE_EVERY_S", 0.0)
    counting = library_module.read_track

    def stopped_at_the_third(payload):
        if len(reads) == 2:
            raise KeyboardInterrupt
        return counting(payload)

    monkeypatch.setattr(library_module, "read_track", stopped_at_the_third)
    with pytest.raises(KeyboardInterrupt):
        tracks.refresh()
    monkeypatch.setattr(library_module, "read_track", counting)

    assert len(tracks.refresh().tracks) == 4
    assert len(reads) == 4


@pytest.mark.parametrize("write", [gpx, tcx, fit])
def test_the_same_activity_is_kept_once_in_any_format(tracks, write):
    fixes = ride(hours=1)
    first = tracks.add(fit(fixes), "watch.fit")
    again = tracks.add(write(fixes), "export")

    assert not again.new
    assert again.track.id == first.track.id
    assert tracks.refresh().files == 1


def test_of_two_copied_formats_the_devices_own_file_is_used(tracks):
    fixes = ride(hours=1)
    (tracks.folder / "a.gpx").write_bytes(gpx(fixes))
    (tracks.folder / "b.fit").write_bytes(fit(fixes))

    listing = tracks.refresh()

    assert [t.name for t in listing.tracks] == ["b.fit"]
    assert [t.name for t in listing.duplicates] == ["a.gpx"]
    assert (tracks.folder / "a.gpx").exists()


def test_two_activities_of_one_minute_stay_two(tracks):
    tracks.add(gpx(ride(hours=1)), "one.gpx")

    assert tracks.add(gpx(ride(hours=1, kmh=30)), "other.gpx").new


@pytest.mark.parametrize(
    "name", ["../../etc/cron.d/x.gpx", "..\\..\\x.gpx", "/abs/x.gpx", ".hidden.gpx", "", "a\x00b"]
)
def test_a_name_never_leaves_the_folder(tracks, name):
    added = tracks.add(gpx(ride(hours=1)), name)

    assert [p.name for p in tracks.folder.glob("*.gpx")] == [added.track.name]
    assert not added.track.name.startswith(".")
    assert "/" not in added.track.name


def test_a_file_without_a_route_is_refused_and_not_kept(tracks):
    with pytest.raises(TrackUnreadable):
        tracks.add(b"<gpx></gpx>", "empty.gpx")

    assert not list(tracks.folder.iterdir())


def test_unreadable_files_are_listed_and_stop_nothing(tracks):
    (tracks.folder / "half.fit").write_bytes(fit(ride(hours=1))[:500])
    (tracks.folder / "good.gpx").write_bytes(gpx(ride(hours=1)))
    (tracks.folder / "notes.txt").write_text("not a track")
    (tracks.folder / "._good.gpx").write_bytes(b"what macOS leaves on a network share")

    listing = tracks.refresh()

    assert [t.problem for t in listing.unreadable] == [TrackProblem.DAMAGED]
    assert listing.files == 2


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every file")
def test_a_file_without_permission_is_tried_again(tracks):
    path = tracks.folder / "ride.gpx"
    path.write_bytes(gpx(ride(hours=1)))
    path.chmod(0)
    assert tracks.refresh().unreadable[0].problem is TrackProblem.NO_ACCESS

    path.chmod(0o600)
    assert len(tracks.refresh().tracks) == 1


def test_a_link_out_of_the_folder_is_not_followed(tracks, tmp_path):
    outside = tmp_path / "outside.gpx"
    outside.write_bytes(gpx(ride(hours=1)))
    (tracks.folder / "link.gpx").symlink_to(outside)

    assert tracks.refresh().files == 0


def test_delete_removes_every_copy_and_only_by_id(tracks):
    kept = tracks.add(gpx(ride(hours=2)), "kept.gpx").track
    gone = tracks.add(gpx(ride(hours=1)), "gone.gpx").track
    (tracks.folder / "copy.gpx").write_bytes(gpx(ride(hours=1)))

    assert tracks.delete("../kept.gpx") == 0
    assert tracks.delete("0" * 64) == 0
    assert tracks.delete(gone.id) == 2
    assert [t.id for t in tracks.refresh().tracks] == [kept.id]


def test_a_deleted_file_leaves_no_place_behind_and_makes_room_at_once(tracks, monkeypatch):
    monkeypatch.setattr(library_module, "MAX_TRACK_FILES", 1)
    gone = tracks.add(gpx(ride(hours=1)), "gone.gpx").track
    tracks.refresh()
    assert str(LAT) in (tracks.folder / INDEX_FILE).read_text()

    tracks.delete(gone.id)

    assert json.loads((tracks.folder / INDEX_FILE).read_text())["files"] == []
    assert tracks.add(gpx(ride(hours=2)), "next.gpx").new


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
def test_a_folder_without_permission_is_said_and_stops_nothing(tracks):
    tracks.add(gpx(ride(hours=1)), "ride.gpx")
    inner = tracks.folder / "2024"
    inner.mkdir()
    try:
        inner.chmod(0)
        listing = tracks.refresh()
        assert listing.closed and len(listing.tracks) == 1

        tracks.folder.chmod(0o500)
        with pytest.raises(TrackFolderClosed):
            tracks.add(gpx(ride(hours=2)), "two.gpx")
        with pytest.raises(TrackFolderClosed):
            tracks.delete(listing.tracks[0].id)

        tracks.folder.chmod(0)
        assert tracks.refresh().closed
    finally:
        tracks.folder.chmod(0o700)
        inner.chmod(0o700)
    assert not tracks.refresh().closed


def test_the_first_read_says_how_far_it_is(tracks):
    for day in range(3):
        fixes = ride(start=START + timedelta(days=day), hours=0.1)
        (tracks.folder / f"{day}.gpx").write_bytes(gpx(fixes))
    said: list[tuple[int, int]] = []

    tracks.refresh(on_read=lambda *numbers: said.append(numbers))
    tracks.refresh(on_read=lambda *numbers: said.append(numbers))

    assert said == [(1, 3), (2, 3), (3, 3)]


def test_a_budget_leaves_the_rest_for_the_next_refresh(tracks):
    for day in range(3):
        fixes = ride(start=START + timedelta(days=day), hours=0.1)
        (tracks.folder / f"{day}.gpx").write_bytes(gpx(fixes))

    first = tracks.refresh(budget_seconds=0)
    assert (len(first.tracks), first.waiting, first.files) == (1, 2, 3)
    assert len(tracks.refresh().tracks) == 3


def test_the_folder_has_a_limit(tracks, monkeypatch):
    monkeypatch.setattr(library_module, "MAX_TRACK_FILES", 1)
    tracks.add(gpx(ride(hours=1)), "one.gpx")
    with pytest.raises(TrackLibraryFull):
        tracks.add(gpx(ride(hours=2)), "two.gpx")

    (tracks.folder / "two.gpx").write_bytes(gpx(ride(hours=2)))
    assert tracks.refresh().ignored == 1


def test_a_missing_folder_is_an_empty_library(tmp_path):
    library = TrackLibrary(tmp_path / "nowhere")

    assert library.refresh().files == 0
    assert not (tmp_path / "nowhere").exists()


def test_a_file_that_changed_since_the_listing_is_not_read_as_the_old_one(tracks):
    track = tracks.add(gpx(ride(hours=1)), "ride.gpx").track
    assert len(tracks.recordings(track)) == 1

    Path(tracks.folder / track.name).write_bytes(gpx(ride(hours=2)))
    with pytest.raises(TrackUnreadable):
        tracks.recordings(track)


def test_a_file_removed_by_hand_can_be_added_again_at_once(tracks):
    payload = gpx(ride(hours=1))
    first = tracks.add(payload, "ride.gpx")
    (tracks.folder / first.track.name).unlink()

    assert tracks.add(payload, "ride.gpx").new
    assert tracks.refresh().files == 1


def test_a_long_upload_is_written_down_as_it_goes(tracks, monkeypatch):
    monkeypatch.setattr(library_module, "_SAVE_EVERY_S", 0.0)
    tracks.add(gpx(ride(hours=1)), "one.gpx")
    # Another process, or the app after a restart, starts from the index alone.
    monkeypatch.setattr(library_module, "_RECENT", {})

    def read_again(*_):
        raise AssertionError("the file was read a second time")

    monkeypatch.setattr(library_module, "_describe", read_again)
    assert len(tracks.refresh().tracks) == 1


def test_a_packed_file_is_kept_as_it_came_and_known_as_the_same_activity(tracks):
    plain = fit(ride(hours=1))
    packed = gzip.compress(plain, mtime=0)

    added = tracks.add(packed, "exports/Ride.FIT.gz")

    assert added.track.name.startswith("Ride-") and added.track.name.endswith(".fit.gz")
    assert (tracks.folder / added.track.name).read_bytes() == packed
    assert not tracks.add(plain, "ride.fit").new
    (tracks.folder / "copied.gpx.gz").write_bytes(
        gzip.compress(gpx(ride(start=START + timedelta(days=2), hours=1)))
    )
    assert len(tracks.refresh().tracks) == 2
