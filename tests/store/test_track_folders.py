"""Folders of track files in the store, on each backend: found, read once, kept while away."""

from __future__ import annotations

import os
import shutil
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from immich_memories.db import Store
from immich_memories.db.tables import track_files, track_lines, track_recordings, tracks
from immich_memories.tracks import looking, scanning
from immich_memories.tracks.files import FolderState
from immich_memories.tracks.library import ScanRunning, TrackLibrary
from immich_memories.tracks.reading import read_track
from tests.tracks.synthetic import START, fit, gpx, ride

AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")


@pytest.fixture(autouse=True)
def no_wait(monkeypatch) -> None:
    monkeypatch.setattr(scanning, "SETTLE_S", 0.0)


@pytest.fixture
def parsed(monkeypatch) -> list[int]:
    """The size of every file that was parsed."""
    sizes: list[int] = []

    def counting(payload):
        sizes.append(len(payload))
        return read_track(payload)

    monkeypatch.setattr(scanning, "read_track", counting)
    return sizes


@pytest.fixture
def mount(tmp_path) -> Path:
    folder = tmp_path / "mount"
    folder.mkdir()
    return folder


@pytest.fixture
def library(store: Store, tmp_path, mount) -> TrackLibrary:
    made = TrackLibrary(tmp_path / "own" / "tracks", [mount], store=store)
    made.folder.mkdir(parents=True)
    return made


def day(number: int, hours: float = 0.1) -> list:
    return ride(start=START + timedelta(days=number), hours=hours)


def rows(store: Store, table: sa.Table) -> int:
    with store.connect() as connection:
        return connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()


@pytest.mark.feature("tracks.folders")
def test_a_read_only_folder_is_read_with_its_subfolders_and_never_written(library, mount):
    (mount / "2024" / "spring").mkdir(parents=True)
    (mount / "2024" / "spring" / "one.fit").write_bytes(fit(day(1)))
    (mount / "two.gpx").write_bytes(gpx(day(2)))
    before = sorted(mount.rglob("*"))
    for folder in (mount / "2024" / "spring", mount / "2024", mount):
        folder.chmod(0o500)
    try:
        listing = library.refresh()
        left_out = [(t.name, t.problem) for t in listing.unreadable], listing.waiting, listing.away
        assert left_out == ([], 0, 0), library.folders()
        assert [t.name for t in listing.tracks] == ["2024/spring/one.fit", "two.gpx"]
        assert len(library.recordings(listing.tracks[0])) == 1
        assert library.delete(listing.tracks[0].id) == 0
    finally:
        for folder in (mount, mount / "2024", mount / "2024" / "spring"):
            folder.chmod(0o700)

    assert sorted(mount.rglob("*")) == before


def test_files_are_read_when_the_clock_was_set_back_since_they_were_noticed(
    library, mount, monkeypatch
):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.scan(reads=False)
    now = time.time
    monkeypatch.setattr(scanning.time, "time", lambda: now() - 3600)

    listing = library.refresh()

    assert ([t.name for t in listing.tracks], listing.waiting) == (["one.gpx"], 0)


def test_a_folder_that_is_a_link_is_read_and_a_link_in_it_is_not(store, tmp_path, mount):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "two.gpx").write_bytes(gpx(day(2)))
    (mount / "more").symlink_to(outside)
    (tmp_path / "link").symlink_to(mount)

    library = TrackLibrary(tmp_path / "own", [tmp_path / "link"], store=store)

    assert [t.name for t in library.refresh().tracks] == ["one.gpx"]


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_a_share_that_is_gone_is_kept_but_not_used_and_comes_back_unread(
    library, store, mount, tmp_path, parsed, how
):
    for number in range(3):
        (mount / f"{number}.gpx").write_bytes(gpx(day(number)))
    assert len(library.refresh().tracks) == 3
    mount.rename(tmp_path / "unplugged")
    if how == "empty":
        mount.mkdir()

    listing = library.refresh()

    folder = library.folders()[1]
    assert (listing.tracks, listing.away) == ((), 3)
    assert (folder.state, folder.files, folder.away) == (FolderState(how), 0, 3)
    assert library.refresh().away == 3
    if how == "empty":
        mount.rmdir()
    (tmp_path / "unplugged").rename(mount)
    assert len(library.refresh().tracks) == 3
    assert library.folders()[1].state is FolderState.OPEN
    assert len(parsed) == 3


@AS_ROOT
def test_a_closed_folder_inside_keeps_its_own_files_only(library, mount):
    (mount / "a").mkdir()
    (mount / "a" / "one.gpx").write_bytes(gpx(day(1)))
    (mount / "two.gpx").write_bytes(gpx(day(2)))
    (mount / "three.gpx").write_bytes(gpx(day(3)))
    library.refresh()
    (mount / "a").chmod(0)
    (mount / "three.gpx").unlink()
    try:
        listing = library.refresh()
    finally:
        (mount / "a").chmod(0o700)

    assert [t.name for t in listing.tracks] == ["two.gpx"]
    folder = library.folders()[1]
    assert (folder.state, folder.away) == (FolderState.PARTLY, 1)
    assert len(library.refresh().tracks) == 2


def test_a_deleted_file_takes_everything_known_of_it_along(library, store, mount):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    (mount / "two.gpx").write_bytes(gpx(day(2)))
    library.refresh()
    (mount / "one.gpx").unlink()

    assert len(library.refresh().tracks) == 1
    assert [rows(store, t) for t in (track_files, tracks, track_recordings, track_lines)] == [1] * 4


def test_the_app_s_own_folder_can_be_emptied(library, store):
    library.add(gpx(day(1)), "one.gpx")
    for path in library.folder.iterdir():
        path.unlink()

    assert library.refresh().files == 0
    assert rows(store, tracks) == 0


def test_one_recording_in_two_folders_counts_once_until_both_are_gone(library, mount, parsed):
    payload = gpx(day(1))
    mine = library.add(payload, "one.gpx").track
    (mount / "copy.gpx").write_bytes(payload)

    listing = library.refresh()
    assert (len(listing.tracks), len(listing.duplicates), len(parsed)) == (1, 1, 1)

    assert library.delete(mine.id) == 1
    (left,) = library.refresh().tracks
    assert left.folder == str(mount)
    assert len(library.recordings(left)) == 1


def test_an_upload_of_what_a_mounted_folder_has_is_already_there(library, mount):
    (mount / "watch.fit").write_bytes(fit(day(1)))
    library.refresh()

    assert not library.add(gpx(day(1)), "export.gpx").new
    assert not list(library.folder.iterdir())


def test_a_renamed_or_touched_file_is_not_parsed_again(library, mount, parsed):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.refresh()
    (mount / "one.gpx").rename(mount / "other.gpx")
    assert [t.name for t in library.refresh().tracks] == ["other.gpx"]
    os.utime(mount / "other.gpx", (1, 1))
    assert len(library.refresh().tracks) == 1

    assert len(parsed) == 1


def test_a_folder_taken_out_of_the_setting_is_forgotten(library, store, mount):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.refresh()

    without = TrackLibrary(library.folder, store=store)
    assert without.kept.listing().files == 0
    without.scan()

    assert rows(store, track_files) == rows(store, tracks) == 0


def test_a_file_that_is_still_copied_waits_until_it_holds_still(library, mount, monkeypatch):
    whole = gpx(day(1))
    path = mount / "one.gpx"
    path.write_bytes(whole[:200])
    monkeypatch.setattr(scanning, "SETTLE_S", 0.5)

    def rest(_seconds):
        path.write_bytes(whole)

    monkeypatch.setattr(scanning.time, "sleep", rest)
    listing = library.refresh()
    assert (listing.waiting, listing.files) == (1, 1)

    monkeypatch.undo()
    monkeypatch.setattr(scanning, "SETTLE_S", 0.0)
    assert len(library.refresh().tracks) == 1


def test_a_scan_that_runs_out_of_time_says_what_waits_and_the_next_goes_on(library, mount, parsed):
    for number in range(4):
        (mount / f"{number}.gpx").write_bytes(gpx(day(number)))
    seen: list[tuple[int, int]] = []

    class Stop(Exception):
        pass

    def stop_after_two(*progress):
        seen.append(progress)
        if len(seen) == 2:
            raise Stop

    with pytest.raises(Stop):
        library.scan(on_read=stop_after_two)

    listing = library.kept.listing()
    assert (len(listing.tracks), listing.waiting) == (2, 2)
    library.scan(until=time.monotonic() - 1)
    assert library.kept.listing().waiting == 2
    # That scan left its look at the folder under way; until it ends, the next one skips the folder.
    if (left := looking._LEFT_BEHIND.get(str(mount))) is not None:
        assert left.done.wait(10)
    library.scan()
    assert (len(library.kept.listing().tracks), len(parsed)) == (4, 4)


def test_a_share_that_hangs_holds_nothing_up(library, mount, monkeypatch):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.add(gpx(day(2)), "two.gpx")
    library.refresh()
    answers = threading.Event()
    real = scanning.look_at

    def hanging(folder, beat, room):
        if folder == mount:
            answers.wait(60)
        return real(folder, beat, room)

    monkeypatch.setattr(scanning, "look_at", hanging)
    monkeypatch.setattr(looking, "SILENCE_S", 0.2)
    try:
        began = time.monotonic()
        listing = library.refresh()
        # The second time it isn't even asked: the first look is still stuck.
        library.refresh()
        assert time.monotonic() - began < 20
        assert [t.folder for t in listing.tracks] == [str(library.folder)]
        assert library.folders()[1].state is FolderState.SILENT
    finally:
        answers.set()
    left = looking._LEFT_BEHIND.get(str(mount))
    assert left is None or left.done.wait(30)
    assert len(library.refresh().tracks) == 2


def test_a_film_in_a_hurry_uses_what_a_slow_share_was_known_to_hold(library, mount, monkeypatch):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.refresh()
    answers = threading.Event()
    monkeypatch.setattr(scanning, "look_at", lambda *_, **__: answers.wait(60))
    try:
        library.scan(until=time.monotonic() + 0.2)
        assert len(library.kept.listing().tracks) == 1
    finally:
        answers.set()


def test_two_scans_never_run_together(library, store, mount, monkeypatch):
    (mount / "one.gpx").write_bytes(gpx(day(1)))
    reading, go_on = threading.Event(), threading.Event()

    def slow(payload):
        reading.set()
        go_on.wait(30)
        return read_track(payload)

    monkeypatch.setattr(scanning, "read_track", slow)
    first = threading.Thread(target=library.scan)
    first.start()
    try:
        assert reading.wait(30)
        second = TrackLibrary(library.folder, [mount], store=store)
        with pytest.raises(ScanRunning):
            second.scan()
        # A film doesn't wait for it either.
        assert second.refresh().waiting == 1
    finally:
        go_on.set()
        first.join(30)
    assert len(library.kept.listing().tracks) == 1


@pytest.mark.parametrize("copied", ["before", "after"])
def test_an_upload_in_the_middle_of_a_look_ends_in_one_row(library, store, monkeypatch, copied):
    """The look can find the uploaded file before its row is there, or miss it altogether."""
    real = scanning.look_at

    def uploading(folder, beat, room):
        if folder != library.folder:
            return real(folder, beat, room)
        if copied == "before":
            library.add(gpx(day(1)), "one.gpx")
            return real(folder, beat, room)
        look = real(folder, beat, room)
        library.add(gpx(day(1)), "one.gpx")
        return look

    monkeypatch.setattr(scanning, "look_at", uploading)
    library.scan()

    assert len(library.kept.listing().tracks) == 1
    assert library.kept.listing().waiting == 0
    assert rows(store, track_files) == rows(store, tracks) == 1


@pytest.mark.slow
def test_uploads_and_scans_side_by_side_lose_nothing(library, store, mount):
    """Two uploaders and a scanner at full speed, with copies of the uploads in the mount."""
    payloads = [gpx(day(number, 0.02)) for number in range(24)]
    for number, payload in enumerate(payloads[:8]):
        (mount / f"{number}.gpx").write_bytes(payload)
    failed: list[BaseException] = []
    uploading = threading.Event()
    uploading.set()

    def guarded(work):
        try:
            work()
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    def upload(mine):
        for payload in mine:
            library.add(payload, "ride.gpx")

    def scan():
        while uploading.is_set():
            library.scan()

    threads = [
        threading.Thread(target=guarded, args=(lambda part=part: upload(part),))
        for part in (payloads[::2], payloads[1::2], payloads[::-1])
    ]
    scanner = threading.Thread(target=guarded, args=(scan,))
    for thread in (scanner, *threads):
        thread.start()
    for thread in threads:
        thread.join(120)
    uploading.clear()
    scanner.join(120)
    library.scan()

    listing = library.kept.listing()
    assert not failed
    assert (len(listing.tracks), listing.waiting) == (24, 0)
    assert rows(store, tracks) == 24
    on_disk = len([p for p in library.folder.iterdir() if not p.name.startswith(".")])
    assert rows(store, track_files) == on_disk + 8


def test_a_scan_without_changes_opens_no_file_and_asks_the_store_a_few_things(
    library, store, mount, monkeypatch
):
    """Thousands of files cost as few statements as three, whatever the machine is doing."""
    statements: list[str] = []
    engine = store.engine

    def count(_c, _cur, statement, *_):
        statements.append(statement)

    def asked() -> int:
        statements.clear()
        library.scan()
        return len(statements)

    def fill(numbers):
        for number in numbers:
            folder = mount / str(number // 500)
            folder.mkdir(exist_ok=True)
            # Every file is refused at its first bytes: this is about the looking.
            (folder / f"{number}.gpx").write_bytes(b"%d" % number)

    fill(range(3))
    library.scan()
    sa.event.listen(engine, "before_cursor_execute", count)
    try:
        few = asked()
        sa.event.remove(engine, "before_cursor_execute", count)
        fill(range(3, 3000))
        library.scan()
        monkeypatch.setattr(scanning, "content_of", None)
        sa.event.listen(engine, "before_cursor_execute", count)
        began = time.monotonic()
        many = asked()
        assert time.monotonic() - began < 30
    finally:
        sa.event.remove(engine, "before_cursor_execute", count)

    assert many == few
    assert len(library.kept.listing().unreadable) == 3000


def test_files_past_the_limit_are_counted_and_said(library, mount, monkeypatch, caplog):
    monkeypatch.setattr(scanning, "MAX_TRACK_FILES", 2)
    library.add(gpx(day(0)), "own.gpx")
    for number in range(1, 4):
        (mount / f"{number}.gpx").write_bytes(gpx(day(number)))

    listing = library.refresh()

    assert (len(listing.tracks), listing.ignored, listing.files) == (2, 2, 4)
    assert "2 track files are not read" in caplog.text


def test_a_page_is_narrowed_by_year_and_sport_newest_first(library, mount):
    for number in range(5):
        start = START + timedelta(days=200 * number)
        fixes = ride(start=start, hours=0.1)
        sport = "hiking" if number % 2 else "cycling"
        (mount / f"{number}.gpx").write_bytes(gpx(fixes, sport=sport))
    (mount / "copy.gpx").write_bytes((mount / "4.gpx").read_bytes())
    (mount / "notes.gpx").write_text("hello")
    library.refresh()
    kept = library.kept

    first, second = (kept.page(offset=offset, limit=4) for offset in (0, 4))

    names = [file.name for page in (first, second) for file, _ in page.files]
    assert names == ["4.gpx", "copy.gpx", "3.gpx", "2.gpx", "1.gpx", "0.gpx", "notes.gpx"]
    assert [again for _, again in first.files] == [False, True, False, False]
    assert (first.total, second.total) == (7, 7)
    years, sports = kept.years_and_sports()
    assert (years, sports) == ([2026, 2025, 2024], ["cycling", "hiking"])
    of_2025 = kept.page(offset=0, limit=9, year=2025)
    assert [file.name for file, _ in of_2025.files] == ["2.gpx"]
    hikes = kept.page(offset=0, limit=9, sport="hiking")
    assert [file.name for file, _ in hikes.files] == ["3.gpx", "1.gpx"]
    shutil.rmtree(mount)


def test_an_older_reading_is_done_again_and_used_until_then(library, store, mount, monkeypatch):
    from immich_memories.tracks import index

    (mount / "one.gpx").write_bytes(gpx(day(1)))
    library.refresh()
    monkeypatch.setattr(index, "READER_VERSION", 99)
    assert len(library.kept.listing().tracks) == 1
    library.scan()

    with store.connect() as connection:
        assert connection.execute(sa.select(tracks.c.reader)).scalar_one() == 99
