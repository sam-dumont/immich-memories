"""The web client reads runs through the same records the terminal reads."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.tracking import RunDatabase
from immich_memories.tracking.models import RunMetadata
from immich_memories.web import mount_web
from immich_memories.web.dependencies import Playback, asset_scope, immich_playback, immich_preview
from tests.web_api_fixtures import api_client, config_in, save_run


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return config_in(tmp_path)


@pytest.fixture
def client(config: Config) -> TestClient:
    return api_client(config)


def _run(config: Config, run_id: str, when: datetime, *, cut: bool) -> None:
    save_run(config, run_id, when=when, cut=cut, memory_type="monthly")


def test_runs_come_newest_first_with_the_pictures_their_cut_plays(client, config):
    _run(config, "20260901_080000_aaaa", datetime(2026, 9, 1, 8, tzinfo=UTC), cut=False)
    _run(config, "20260913_080000_bbbb", datetime(2026, 9, 13, 8, tzinfo=UTC), cut=True)

    page = client.get("/api/v1/runs").json()

    assert [run["run_id"] for run in page["runs"]] == [
        "20260913_080000_bbbb",
        "20260901_080000_aaaa",
    ]
    assert page["runs"][0]["preview_asset_ids"] == ["garden-1", "lake-1"]
    assert page["runs"][1]["preview_asset_ids"] == []
    assert page["runs"][0]["created_at"] == "2026-09-13T08:00:00Z"


def test_each_run_names_every_person_it_was_about(client, config):
    save_run(
        config,
        "20260913_080000_pair",
        cut=False,
        person_name="Kit",
        person_names=("Kit", "Pat"),
    )
    # Recorded before runs kept every name: its one person still shows.
    save_run(config, "20260901_080000_kit1", cut=False, person_name="Kit")
    save_run(config, "20260801_080000_none", cut=False)

    runs = {run["run_id"]: run["people"] for run in client.get("/api/v1/runs").json()["runs"]}

    assert runs == {
        "20260913_080000_pair": ["Kit", "Pat"],
        "20260901_080000_kit1": ["Kit"],
        "20260801_080000_none": [],
    }


@pytest.mark.parametrize("memory_type", ["album", "trip"])
def test_a_film_made_from_an_album_names_it_even_when_the_album_is_a_trip(
    client, config, memory_type
):
    from immich_memories.operations.run_index import attempt_dir_for_run
    from immich_memories.processing.render_inputs import write_cut_titles

    run_id = "20260913_080000_road"
    save_run(config, run_id, cut=True, memory_type=memory_type)
    write_cut_titles(
        attempt_dir_for_run(run_id, store=open_store(config)),
        title=None,
        subtitle=None,
        source=None,
        preset_params={"album_id": "album-1", "album_name": "The road north"},
    )

    assert client.get("/api/v1/runs").json()["runs"][0]["album_name"] == "The road north"
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert (run["memory_type"], run["album_name"]) == (memory_type, "The road north")


def test_a_run_not_made_from_an_album_names_none(client, config):
    save_run(config, "20260913_080000_trip", cut=True, memory_type="trip")

    assert client.get("/api/v1/runs").json()["runs"][0]["album_name"] is None


def _jpeg(px: int) -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (px, px), "teal").save(buffer, "JPEG")
    return buffer.getvalue()


def test_a_thumbnail_the_cache_lacks_is_fetched_from_immich_once(client, config):
    fetched: list[str] = []

    def fetch(asset_id: str, _account: str) -> bytes:
        fetched.append(asset_id)
        return _jpeg(1440)

    # WHY: Immich is the external boundary; the unit tier has no Immich to read from.
    client.app.dependency_overrides[immich_preview] = lambda: fetch
    asset = "0b7a58b4-7f5e-4c3b-9d1e-1f2a3b4c5d6e"

    first = client.get(f"/api/v1/assets/{asset}/thumbnail")
    second = client.get(f"/api/v1/assets/{asset}/thumbnail")

    assert first.status_code == second.status_code == 200
    assert first.headers["content-type"] == "image/jpeg"
    assert fetched == [asset]


def test_the_client_reads_its_language_from_the_shared_interface_catalogue(client):
    answer = client.get("/api/v1/i18n", headers={"Accept-Language": "fr-BE,fr;q=0.9"}).json()

    assert answer["locale"] == "fr"
    assert answer["messages"]["Back to runs"] == "Retour aux exécutions"


@pytest.mark.parametrize(
    ("language", "categories", "forms"),
    [
        ("fr", ["one", "other"], ["{n} photo", "{n} photos"]),
        ("ru", ["one", "few", "many"], ["{n} фотография", "{n} фотографии", "{n} фотографий"]),
        ("ja", ["other"], ["写真 {n} 枚"]),
    ],
)
def test_a_count_gets_every_plural_form_its_language_writes(client, language, categories, forms):
    # The client picks a form with the browser's plural rules: each form says which rule it is.
    answer = client.get("/api/v1/i18n", params={"preference": language}).json()

    assert answer["plural_forms"] == categories
    assert answer["plurals"]["{n} photo"] == forms
    assert "{n} photo" not in answer["messages"]


def test_a_deep_link_into_the_client_loads_the_app_and_assets_load_as_files(tmp_path):
    built = tmp_path / "client"
    (built / "_app").mkdir(parents=True)
    (built / "index.html").write_text("<div id=app></div>")
    (built / "_app" / "start.js").write_text("export {}")
    app = FastAPI()
    mount_web(app, client_dir=built)
    browser = TestClient(app)

    assert browser.get("/app/runs/20260913_080000_bbbb").text == "<div id=app></div>"
    assert browser.get("/app/_app/start.js").text == "export {}"
    assert browser.get("/app/_app/missing.js").status_code == 404
    (tmp_path / "secret.txt").write_text("private")
    assert browser.get("/app/_app/..%2F..%2Fsecret.txt").status_code == 404


def test_a_checkout_without_a_built_client_says_how_to_build_it(tmp_path):
    """A source checkout has no client until `make web-build` runs (#1580): say so, not 404."""
    app = FastAPI()
    mount_web(app, client_dir=tmp_path / "client")
    page = TestClient(app).get("/app/runs")

    assert page.status_code == 503
    assert "make web-build" in page.text
    assert page.headers["content-type"].startswith("text/html")


def test_the_client_api_answers_401_while_the_client_page_goes_to_login():
    from immich_memories.web.server import unauthenticated_response

    assert unauthenticated_response("/api/v1/runs").status_code == 401
    assert unauthenticated_response("/app/runs").status_code == 307


def test_runs_filter_by_status_and_page_forward(client, config):
    for day in range(1, 4):
        _run(config, f"2026090{day}_080000_aaaa", datetime(2026, 9, day, tzinfo=UTC), cut=False)
    RunDatabase(open_store(config)).save_run(
        RunMetadata(
            run_id="20260904_080000_ffff",
            created_at=datetime(2026, 9, 4, tzinfo=UTC),
            status="failed",
        )
    )

    failed = client.get("/api/v1/runs", params={"status": "failed"}).json()
    first = client.get("/api/v1/runs", params={"status": "completed", "limit": 2}).json()
    rest = client.get(
        "/api/v1/runs", params={"status": "completed", "offset": first["next_offset"]}
    ).json()

    assert [run["run_id"] for run in failed["runs"]] == ["20260904_080000_ffff"]
    assert len(first["runs"]) == 2 and first["next_offset"] == 2
    assert [run["run_id"] for run in rest["runs"]] == ["20260901_080000_aaaa"]
    assert rest["next_offset"] is None


def test_a_video_streams_the_range_the_browser_asked_immich_for(client):
    asked: list[tuple[str, str, str | None]] = []

    def playback(asset_id: str, account: str, byte_range: str | None) -> Playback:
        asked.append((asset_id, account, byte_range))
        return Playback(
            status=206,
            headers={"content-range": "bytes 100-199/5000", "content-length": "100"},
            chunks=iter([b"x" * 100]),
        )

    # WHY: Immich is the external boundary; the unit tier has no Immich to stream from.
    client.app.dependency_overrides[immich_playback] = lambda: playback
    asset = "0b7a58b4-7f5e-4c3b-9d1e-1f2a3b4c5d6e"

    response = client.get(f"/api/v1/assets/{asset}/video", headers={"Range": "bytes=100-199"})

    assert asked == [(asset, "primary", "bytes=100-199")]
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 100-199/5000"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == b"x" * 100


def test_a_video_outside_every_configured_account_never_opens_playback(client):
    opened: list[str] = []

    def playback(asset_id: str, account: str, byte_range: str | None) -> Playback | None:
        opened.append(asset_id)
        return None

    client.app.dependency_overrides[asset_scope] = lambda: lambda _asset_id: None
    client.app.dependency_overrides[immich_playback] = lambda: playback

    response = client.get("/api/v1/assets/out-of-scope/video")

    assert response.status_code == 404
    assert opened == [], "a scoped-out id must never reach the playback opener"


def test_the_picker_offers_every_interface_language_in_its_own_name(client):
    languages = client.get("/api/v1/i18n").json()["languages"]

    assert {"code": "fr", "name": "Français"} in languages
    assert {"code": "de", "name": "Deutsch"} in languages
    # As language pickers usually are: by each language's own name, accents folded, Latin
    # scripts first and the others after.
    names = [language["name"] for language in languages]
    assert (
        names.index("Deutsch")
        < names.index("English")
        < names.index("Español")
        < names.index("Français")
    )
    assert names.index("Svenska") < names.index("Русский") < names.index("日本語")


def _run_with_a_warning(config: Config, film_language: str) -> str:
    from immich_memories.operational_warnings import coded

    config.title_screens.locale = film_language
    warning = coded("selection_short", selected="59.0", requested="120.0", budget="98.5")
    save_run(config, "20260913_080000_cccc", cut=False, warnings=[warning])
    return "/api/v1/runs/20260913_080000_cccc"


def _warning(client: TestClient, path: str, **headers: str) -> str:
    return client.get(path, headers=headers).json()["warnings"][0]


def test_a_french_page_reads_an_english_films_warning_in_french(client, config):
    path = _run_with_a_warning(config, "en")

    assert "Sélection" not in _warning(client, path, **{"accept-language": "fr"})
    assert _warning(client, path, **{"accept-language": "fr"}).startswith("59.0 s de photos")


def test_an_english_page_reads_a_french_films_warning_in_english(client, config):
    path = _run_with_a_warning(config, "fr")

    assert _warning(client, path, **{"accept-language": "en"}).startswith("Selected 59.0s")


def test_the_language_the_viewer_chose_beats_the_browsers(client, config):
    path = _run_with_a_warning(config, "en")

    headers = {"accept-language": "en", "x-ui-language": "fr"}

    assert _warning(client, path, **headers).startswith("59.0 s de photos")


def test_a_caller_that_names_no_language_gets_the_films(client, config):
    path = _run_with_a_warning(config, "fr")

    assert _warning(client, path).startswith("59.0 s de photos")
