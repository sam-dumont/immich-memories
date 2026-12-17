"""The run page's Make an album: the same album step as `runs album` (#3011)."""

from __future__ import annotations

import json
from contextlib import nullcontext

import httpx

from immich_memories.db import open_store
from immich_memories.operations.album_stills import STILLS_FILE
from immich_memories.tracking import RunDatabase
from immich_memories.web.run_upload import immich_opener
from tests.conftest import make_asset
from tests.immich_fakes import fake_immich_client
from tests.web_api_fixtures import api_client, config_in, save_run
from tests.web_server_fixtures import basic_auth_config, server_client

RUN = "20261207_120000_aaaa"


def _setup(tmp_path, **run_fields):
    config = config_in(tmp_path)
    config.immich.public_url = "https://photos.example"
    attempt = save_run(config, RUN, **run_fields)
    # A still an earlier photos-only album made of the cut's video: tests/test_album_stills.py.
    (attempt / STILLS_FILE).write_text(
        json.dumps({RUN: {"lake-1": {"still": "still-kept", "stacked": True}}})
    )
    # WHY: Immich is the external boundary; making and filling the album are its writes.
    fake = fake_immich_client()
    fake.get_albums.return_value = []
    fake.create_album.return_value = "album-new"
    fake.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": True} for asset_id in ids
    ]
    fake.get_asset.return_value = make_asset("still-kept")
    client = api_client(config)
    client.app.dependency_overrides[immich_opener] = lambda: lambda: nullcontext(fake)
    return config, client, fake


def test_make_an_album_makes_it_and_the_run_page_links_it(tmp_path):
    config, client, fake = _setup(tmp_path)

    response = client.post(f"/api/v1/runs/{RUN}/album", json={})

    assert response.status_code == 200
    body = response.json()
    assert (body["album_id"], body["created"], body["added"]) == ("album-new", True, 2)
    assert body["stills"] == 0
    assert body["album_url"] == "https://photos.example/albums/album-new"
    fake.add_assets_to_album.assert_called_once_with("album-new", ["garden-1", "lake-1"])
    run = client.get(f"/api/v1/runs/{RUN}").json()
    assert run["immich_album_id"] == "album-new"
    assert run["immich_album_url"] == "https://photos.example/albums/album-new"
    assert RunDatabase(open_store(config)).get_run(RUN).output_path is None


def test_photos_only_and_a_second_press_add_to_the_same_album(tmp_path):
    _, client, fake = _setup(tmp_path, immich_album_id="album-kept")
    fake.get_albums.return_value = [{"id": "album-kept", "albumName": "June"}]

    response = client.post(f"/api/v1/runs/{RUN}/album", json={"photos_only": True})

    assert response.status_code == 200
    assert (response.json()["created"], response.json()["stills"]) == (False, 1)
    fake.create_album.assert_not_called()
    fake.add_assets_to_album.assert_called_once_with("album-kept", ["garden-1", "still-kept"])
    fake.upload_asset.assert_not_called()


def test_an_unknown_run_is_not_found(tmp_path):
    _, client, _ = _setup(tmp_path)

    assert client.post("/api/v1/runs/nope/album", json={}).status_code == 404


def test_an_immich_failure_names_the_album_step_and_not_the_server(tmp_path):
    config, client, fake = _setup(tmp_path)
    config.immich.api_key = "secret-key-value"
    fake.get_albums.side_effect = httpx.ConnectError("cannot reach http://immich.internal.example")

    response = client.post(f"/api/v1/runs/{RUN}/album", json={})

    assert response.status_code == 502
    assert "album step" in response.json()["detail"]
    assert "immich.internal.example" not in response.text
    assert "secret-key-value" not in response.text


def test_making_an_album_needs_sign_in_and_never_opens_immich(monkeypatch, tmp_path):
    config = basic_auth_config()
    config.cache.directory = str(tmp_path / "cache")
    client = server_client(monkeypatch, config)
    opened = []
    client.app.dependency_overrides[immich_opener] = lambda: lambda: opened.append(1)

    response = client.post(f"/api/v1/runs/{RUN}/album", json={}, headers={"Host": "localhost"})

    assert response.status_code == 401
    assert opened == []


def test_an_album_request_from_another_site_is_refused_before_immich(monkeypatch, tmp_path):
    config = config_in(tmp_path)
    config.auth.enabled = False  # the origin check alone, on an open local server
    client = server_client(monkeypatch, config)
    client.base_url = "http://localhost:8080"
    opened = []
    client.app.dependency_overrides[immich_opener] = lambda: lambda: opened.append(1)

    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://evil.example"}):
        response = client.post(f"/api/v1/runs/{RUN}/album", json={}, headers=headers)
        assert response.status_code == 403, headers
    assert opened == []
