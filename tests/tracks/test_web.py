"""Track files through the browser's API: add, list, delete, and what is refused."""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from immich_memories.tracks import reading, scanning
from immich_memories.tracks.library import TrackLibrary, track_library
from immich_memories.web import mount_web, track_routes
from immich_memories.web.track_scans import TrackScans
from tests.tracks.synthetic import START, fit, gpx, ride


@pytest.fixture
def library(tmp_path) -> TrackLibrary:
    return TrackLibrary(tmp_path / "tracks")


@pytest.fixture
def scans(library) -> TrackScans:
    """The timed scans without their thread: a test runs a round itself."""
    return TrackScans(library=lambda: library)


@pytest.fixture
def client(library, scans) -> TestClient:
    app = FastAPI()
    mount_web(app)
    app.dependency_overrides[track_library] = lambda: library
    app.dependency_overrides[track_routes.scans] = lambda: scans
    return TestClient(app)


def upload(client: TestClient, payload: bytes, name: str = "ride.gpx"):
    return client.post("/api/v1/tracks", files={"file": (name, payload, "text/html")})


@pytest.mark.feature("tracks.keep")
def test_a_file_is_added_listed_and_deleted(client, library):
    added = upload(client, gpx(ride(hours=2)), "Evening ride.gpx")
    listed = client.get("/api/v1/tracks").json()

    assert added.status_code == 201 and added.json()["new"]
    (track,) = listed["tracks"]
    assert (track["seconds"], round(track["metres"], -2), track["sport"]) == (
        7200,
        40000,
        "cycling",
    )
    assert track["started"] == "2024-06-01T08:00:00Z"
    assert (track["folder"], track["own"]) == (str(library.folder), True)

    assert client.delete(f"/api/v1/tracks/{track['id']}").status_code == 204
    assert client.delete(f"/api/v1/tracks/{track['id']}").status_code == 404
    assert client.get("/api/v1/tracks").json()["tracks"] == []


def test_the_answer_says_no_position(client):
    added = upload(client, gpx(ride(hours=2)))

    # With its dot: the answer names the folder, and pytest numbers those (`pytest-3004`).
    assert "-30." not in added.text and "origin" not in client.get("/api/v1/tracks").text


def test_the_same_activity_in_another_format_is_not_written_again(client, library):
    upload(client, fit(ride(hours=1)), "watch.fit")
    again = upload(client, gpx(ride(hours=1)), "export.gpx")

    assert again.status_code == 200 and not again.json()["new"]
    assert library.refresh().files == 1


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        (b"<html>", "not_a_track"),
        (b"", "not_a_track"),
        (fit(ride(hours=1))[:-40], "damaged"),
        (gpx(ride(hours=1), sport="VirtualRide"), "not_outdoors"),
        (gpx([]), "no_route"),
    ],
)
def test_a_file_without_a_real_route_is_refused_with_its_reason(client, library, payload, problem):
    refused = upload(client, payload)

    assert (refused.status_code, refused.json()["detail"]) == (422, problem)
    assert not library.folder.exists()


def test_a_file_over_the_limit_and_a_full_folder_are_refused(client, monkeypatch):
    monkeypatch.setattr(scanning, "MAX_TRACK_FILES", 1)
    upload(client, gpx(ride(hours=1)))
    full = upload(client, gpx(ride(hours=2)))
    assert (full.status_code, full.json()["detail"]) == (409, "full")

    monkeypatch.setattr(track_routes, "MAX_TRACK_BYTES", 1000)
    monkeypatch.setattr(reading, "MAX_TRACK_BYTES", 1000)
    large = upload(client, gpx(ride(hours=3)))
    assert (large.status_code, large.json()["detail"]) == (413, "too_large")


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
def test_a_folder_the_app_may_not_open_is_a_reason_and_no_failure(client, library):
    track = upload(client, gpx(ride(hours=1))).json()["track"]
    try:
        library.folder.chmod(0o500)
        for answer in (
            upload(client, gpx(ride(hours=2))),
            client.delete(f"/api/v1/tracks/{track['id']}"),
        ):
            assert (answer.status_code, answer.json()["detail"]) == (409, "closed")
        library.folder.chmod(0)
        library.scan()
        (folder,) = client.get("/api/v1/tracks/status").json()["folders"]
        assert (folder["state"], folder["away"]) == ("closed", 1)
    finally:
        library.folder.chmod(0o700)


@pytest.mark.parametrize("track_id", ["..%2F..%2Fconfig.yaml", "ride.gpx", "0" * 64])
def test_deleting_takes_an_id_and_never_a_path(client, library, track_id):
    (library.folder.parent / "config.yaml").write_text("kept")
    upload(client, gpx(ride(hours=1)))

    assert client.delete(f"/api/v1/tracks/{track_id}").status_code in {404, 405}
    assert (library.folder.parent / "config.yaml").exists()
    assert library.refresh().files == 1


def test_the_list_comes_in_pages_of_one_year_or_sport(client, library):
    library.ensure_folder()
    for number in range(5):
        rides = ride(start=START + timedelta(days=200 * number), hours=0.1)
        payload = gpx(rides, sport="hiking" if number % 2 else "cycling")
        (library.folder / f"{number}.gpx").write_bytes(payload)
    library.scan()

    def page(query: str) -> tuple[list[str], int, int | None]:
        answer = client.get(f"/api/v1/tracks?{query}").json()
        return [t["name"][0] for t in answer["tracks"]], answer["total"], answer["next_offset"]

    assert page("limit=2") == (["4", "3"], 5, 2)
    assert page("limit=2&offset=4") == (["0"], 5, None)
    assert page("sport=hiking") == (["3", "1"], 2, None)
    assert page("year=2024&sport=cycling") == (["0"], 1, None)
    answer = client.get("/api/v1/tracks").json()
    assert (answer["years"], answer["sports"]) == ([2026, 2025, 2024], ["cycling", "hiking"])


def test_a_mounted_folder_is_shown_and_its_files_are_not_deleted(tmp_path, scans):
    mount = tmp_path / "mount"
    mount.mkdir()
    (mount / "one.gpx").write_bytes(gpx(ride(hours=1)))
    library = TrackLibrary(tmp_path / "tracks", [mount])
    library.scan()
    app = FastAPI()
    mount_web(app)
    app.dependency_overrides[track_library] = lambda: library
    client = TestClient(app)

    (track,) = client.get("/api/v1/tracks").json()["tracks"]
    refused = client.delete(f"/api/v1/tracks/{track['id']}")

    assert not track["own"]
    assert (refused.status_code, (mount / "one.gpx").exists()) == (404, True)
    own, mounted = client.get("/api/v1/tracks/status").json()["folders"]
    assert (own["own"], own["state"]) == (True, "missing")
    assert (mounted["own"], mounted["state"], mounted["files"]) == (False, "open", 1)
    assert mounted["looked_at"].endswith("Z")


def test_scan_now_answers_at_once_and_the_status_says_it_runs(client, scans):
    assert not client.get("/api/v1/tracks/status").json()["scanning"]

    assert client.post("/api/v1/tracks/scan").status_code == 202
    assert client.get("/api/v1/tracks/status").json()["scanning"]

    scans.tick()
    status = client.get("/api/v1/tracks/status").json()
    assert not status["scanning"] and not status["failed"]
