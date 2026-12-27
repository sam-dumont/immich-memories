"""`immich-memories tracks`: add files from the terminal and list what is kept."""

from __future__ import annotations

import gzip
import os
import zipfile
from datetime import timedelta

import pytest
from click.testing import CliRunner

from immich_memories.cli import main
from immich_memories.tracks import library as library_module
from immich_memories.tracks import sources
from immich_memories.tracks.library import TrackLibrary
from tests.tracks.synthetic import START, fit, gpx, ride, tcx


@pytest.fixture
def library(tmp_path, monkeypatch) -> TrackLibrary:
    kept = TrackLibrary(tmp_path / "kept")
    # WHY: the real folder is in the home of whoever runs the tests.
    monkeypatch.setattr(library_module, "track_library", lambda: kept)
    return kept


def run(*args: str):
    return CliRunner().invoke(main, ["tracks", *args], env={"COLUMNS": "200"})


@pytest.mark.feature("tracks.cli")
def test_files_are_added_once_and_listed(library, tmp_path):
    first, copy = tmp_path / "ride.fit", tmp_path / "export.gpx"
    first.write_bytes(fit(ride(hours=2)))
    copy.write_bytes(gpx(ride(hours=2)))

    added = run("add", str(first), str(copy))
    listed = run("list")

    assert added.exit_code == 0
    assert "1 added, 1 already there, 0 skipped" in added.output
    assert "40.0 km" in listed.output and "2:00" in listed.output
    assert first.exists() and copy.exists()


def test_a_bad_file_is_named_the_good_one_is_kept_and_the_exit_says_so(library, tmp_path):
    bad, good = tmp_path / "notes.gpx", tmp_path / "ride.gpx"
    bad.write_text("hello")
    good.write_bytes(gpx(ride(hours=1)))

    result = run("add", str(bad), str(good))

    assert result.exit_code == 1
    assert "notes.gpx: not a GPX, TCX or FIT file" in result.output
    assert library.refresh().files == 1


def test_an_empty_folder_says_where_to_put_files(library):
    result = run("list")

    assert result.exit_code == 0 and "No track files yet" in result.output
    assert library.folder.is_dir()


def test_many_files_are_added_at_once_and_a_second_time_adds_nothing(library, tmp_path):
    """More files than one line of progress covers: some twice, some broken or indoors."""
    history = tmp_path / "history"
    for number in range(120):
        year = history / str(number // 50)
        year.mkdir(parents=True, exist_ok=True)
        fixes = ride(start=START - timedelta(days=number), hours=0.05)
        if number < 40:
            (year / f"{number}.fit").write_bytes(fit(fixes))
        elif number < 80:
            (year / f"{number}.tcx").write_bytes(tcx(fixes))
        else:
            # The site's export of a ride whose FIT file is there as well.
            copied = ride(start=START - timedelta(days=number - 80), hours=0.05)
            (year / f"{number}.gpx").write_bytes(gpx(copied))
    (history / "cut-off.fit").write_bytes(fit(ride(hours=1))[:-9])
    for number in range(3):
        rides = ride(start=START + timedelta(days=number + 1), hours=1)
        (history / f"indoor-{number}.fit").write_bytes(fit(rides, detail=6))
    (history / "notes.txt").write_text("not a track, not touched")

    first = run("add", str(history))
    again = run("add", str(history))

    assert first.exit_code == again.exit_code == 1
    assert "80 added, 40 already there, 4 skipped" in first.output
    assert "Skipped, damaged, or not complete: 1" in first.output
    assert "real: 3" in first.output
    assert "100 files done" in first.output and "notes.txt" not in first.output
    assert "0 added, 120 already there, 4 skipped" in again.output
    assert len(library.refresh().tracks) == 80


def test_a_zip_is_read_without_writing_outside_the_folder(library, tmp_path):
    archive = tmp_path / "export.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("activities/one.fit.gz", gzip.compress(fit(ride(hours=1))))
        out.writestr("../../escape.gpx", gpx(ride(start=START + timedelta(days=1), hours=1)))
        out.writestr("activities/huge.gpx", b" " * (26 * 1024**2))
        out.writestr("profile.csv", "name")

    result = run("add", str(archive))

    assert "2 added, 0 already there, 1 skipped" in result.output
    assert "huge.gpx: larger than 25 MB" in result.output
    kept = [path.name for path in library.folder.iterdir() if not path.name.startswith(".")]
    assert len(kept) == 2 and not (tmp_path / "escape.gpx").exists()


def test_no_more_of_a_zip_member_is_unpacked_than_a_file_may_hold(tmp_path, monkeypatch):
    """A zip bomb is refused by its first bytes, not after the memory is full of it."""
    monkeypatch.setattr(sources, "MAX_TRACK_BYTES", 1000)
    archive = tmp_path / "export.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("huge.gpx", b" " * 1_000_000)

    members = sources.payloads_in([archive])
    _, read = next(members)

    assert len(read()) == 1001


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
def test_a_folder_the_app_may_not_open_is_named_and_nothing_fails(library, tmp_path):
    one = tmp_path / "one.gpx"
    one.write_bytes(gpx(ride(hours=1)))
    library.ensure_folder()
    library.folder.chmod(0o500)
    try:
        added = run("add", str(one))
        library.folder.chmod(0)
        listed = run("list")
    finally:
        library.folder.chmod(0o700)

    assert added.exit_code == 1 and "its permissions" in added.output
    assert listed.exit_code == 0 and "its permissions" in listed.output


def test_a_broken_zip_or_a_folder_without_tracks_is_an_error(library, tmp_path):
    broken, empty = tmp_path / "broken.zip", tmp_path / "empty"
    broken.write_text("not a zip")
    empty.mkdir()

    assert "broken.zip: damaged" in run("add", str(broken)).output
    nothing = run("add", str(empty))
    assert nothing.exit_code == 1 and "No GPX, TCX or FIT files there" in nothing.output


def test_a_scan_reads_every_folder_and_says_what_is_wrong_with_one(library, tmp_path, monkeypatch):
    mount, gone = tmp_path / "mount", tmp_path / "gone"
    (mount / "2024").mkdir(parents=True)
    (mount / "2024" / "ride.fit").write_bytes(fit(ride(hours=1)))
    (mount / "broken.fit").write_bytes(fit(ride(hours=1))[:-9])
    library.ensure_folder()
    both = TrackLibrary(library.folder, [mount, gone])
    # WHY: the real folder is in the home of whoever runs the tests.
    monkeypatch.setattr(library_module, "track_library", lambda: both)

    result = run("scan")

    assert result.exit_code == 0
    assert "1 track files, 1 can't be used" in result.output
    assert "(only read)" in result.output and "It is not there now." in result.output


def test_a_second_scan_at_the_same_time_says_so(library, monkeypatch):
    def running(**_):
        raise library_module.ScanRunning

    monkeypatch.setattr(library, "scan", running)

    result = run("scan")

    assert result.exit_code == 75 and "Another scan is running" in result.output
