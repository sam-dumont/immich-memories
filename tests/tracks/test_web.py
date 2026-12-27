"""Track files through the browser's API: add, list, delete, and what is refused."""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from immich_memories.tracks import library as library_module
from immich_memories.tracks import reading
from immich_memories.tracks.library import TrackLibrary, track_library
from immich_memories.web import mount_web, track_routes
from tests.tracks.synthetic import fit, gpx, ride


@pytest.fixture
def library(tmp_path) -> TrackLibrary:
    return TrackLibrary(tmp_path / "tracks")


@pytest.fixture
def client(library) -> TestClient:
    app = FastAPI()
    mount_web(app)
    app.dependency_overrides[track_library] = lambda: library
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
    assert listed["folder"] == str(library.folder)

    assert client.delete(f"/api/v1/tracks/{track['id']}").status_code == 204
    assert client.delete(f"/api/v1/tracks/{track['id']}").status_code == 404
    assert client.get("/api/v1/tracks").json()["tracks"] == []


def test_the_answer_says_no_position(client):
    added = upload(client, gpx(ride(hours=2)))

    assert "-30" not in added.text and "origin" not in client.get("/api/v1/tracks").text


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
    monkeypatch.setattr(library_module, "MAX_TRACK_FILES", 1)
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
        listed = client.get("/api/v1/tracks")
        assert listed.status_code == 200 and listed.json()["closed"]
    finally:
        library.folder.chmod(0o700)


@pytest.mark.parametrize("track_id", ["..%2F..%2Fconfig.yaml", "ride.gpx", "0" * 64])
def test_deleting_takes_an_id_and_never_a_path(client, library, track_id):
    (library.folder.parent / "config.yaml").write_text("kept")
    upload(client, gpx(ride(hours=1)))

    assert client.delete(f"/api/v1/tracks/{track_id}").status_code in {404, 405}
    assert (library.folder.parent / "config.yaml").exists()
    assert library.refresh().files == 1


def test_a_folder_filled_by_hand_is_read_a_little_at_a_time(client, library, monkeypatch):
    monkeypatch.setattr(track_routes, "_LIST_BUDGET_S", 0.0)
    library.ensure_folder()
    for hours in (1, 2, 3):
        (library.folder / f"{hours}.gpx").write_bytes(gpx(ride(hours=hours)))

    seen = [client.get("/api/v1/tracks").json() for _ in range(3)]

    assert [answer["waiting"] for answer in seen] == [2, 1, 0]
    assert len(seen[-1]["tracks"]) == 3
