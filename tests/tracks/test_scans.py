"""The web app's timed scans: when one starts, and what a failure leaves behind."""

from __future__ import annotations

import subprocess
import time
from types import SimpleNamespace

import pytest

from immich_memories.config.loader import Config
from immich_memories.tracks.library import SCAN_RUNNING_EXIT, TrackLibrary
from immich_memories.web import track_scans
from immich_memories.web.track_scans import TrackScans
from tests.tracks.synthetic import gpx, ride


@pytest.fixture
def config() -> Config:
    return Config()


@pytest.fixture
def library(tmp_path) -> TrackLibrary:
    made = TrackLibrary(tmp_path / "tracks")
    made.ensure_folder()
    return made


@pytest.fixture
def children(library, monkeypatch) -> list[list[str]]:
    """The commands started; each does in this process what the real one does in its own."""
    started: list[list[str]] = []

    def start(argv, **_):
        started.append(argv)
        library.scan()
        return SimpleNamespace(pid=0, wait=lambda: 0, terminate=lambda: None)

    # WHY: a real child loads the whole package for a second; the browser test starts real ones.
    monkeypatch.setattr(track_scans.subprocess, "Popen", start)
    monkeypatch.setattr(track_scans.os, "setpriority", lambda *_: None)
    return started


@pytest.fixture
def scans(config, library) -> TrackScans:
    return TrackScans(lambda: config, lambda: library)


@pytest.mark.feature("tracks.folders")
def test_files_copied_by_hand_are_read_without_anybody_opening_the_page(scans, library, children):
    scans.tick()
    assert not children
    (library.folder / "ride.gpx").write_bytes(gpx(ride(hours=1)))
    scans.tick()
    assert library.kept.listing().files == 0

    scans._ended = time.monotonic() - 11 * 60
    scans.tick()

    assert children[0][-2:] == ["tracks", "scan"]
    assert len(library.kept.listing().tracks) == 1


def test_a_changed_folder_setting_is_scanned_at_once_even_without_a_timer(
    scans, config, library, children
):
    config.tracks.scan_minutes = 0
    (library.folder / "ride.gpx").write_bytes(gpx(ride(hours=1)))
    scans.tick()
    assert library.kept.folders()[0].looked_at is None

    config.tracks.folders = ["/tracks"]
    scans.tick()

    assert len(library.kept.listing().tracks) == 1


def test_a_failed_scan_is_said_without_a_path_and_tried_again_later(config, library, caplog):
    def broken() -> TrackLibrary:
        raise OSError("/secret/path")

    scans = TrackScans(lambda: config, broken)
    scans.tick()
    scans.tick()

    assert scans.failed and not scans.running
    assert caplog.text.count("could not be scanned: OSError") == 1
    assert "secret" not in caplog.text
    scans._library = lambda: library
    scans.ask()
    scans.tick()
    assert not scans.failed


@pytest.mark.parametrize(("code", "failed"), [(SCAN_RUNNING_EXIT, False), (1, True)])
def test_a_child_that_found_another_scan_running_did_not_fail(
    scans, library, monkeypatch, code, failed
):
    child = SimpleNamespace(pid=0, wait=lambda: code, terminate=lambda: None)
    monkeypatch.setattr(track_scans.subprocess, "Popen", lambda *_, **__: child)
    monkeypatch.setattr(track_scans.os, "setpriority", lambda *_: None)
    (library.folder / "ride.gpx").write_bytes(gpx(ride(hours=1)))

    scans.tick()

    assert scans.failed is failed


def test_stopping_ends_the_child_that_reads(scans, library, monkeypatch):
    children: list[subprocess.Popen] = []
    real = subprocess.Popen

    def slow(*_, **__):
        children.append(real(["sleep", "60"]))
        return children[0]

    monkeypatch.setattr(track_scans.subprocess, "Popen", slow)
    (library.folder / "ride.gpx").write_bytes(gpx(ride(hours=1)))
    scans.start()
    deadline = time.monotonic() + 30
    while scans._child is None and time.monotonic() < deadline:
        time.sleep(0.01)

    scans.stop()

    assert children[0].wait(30) != 0
    while scans.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not scans.running and not scans.failed
