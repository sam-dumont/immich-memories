"""Settings show each setting and its source, save edits to the database, and empty the caches."""

from __future__ import annotations

import pytest

from immich_memories.config.loader import set_config
from tests.web_api_fixtures import api_client, config_in


def _settings_client(tmp_path, monkeypatch, config_text: str = ""):
    from immich_memories.config.loader import load_config
    from immich_memories.web.dependencies import config_file

    path = tmp_path / "config.yaml"
    path.write_text(config_text)
    load_config(path)
    client = api_client(config_in(tmp_path))
    client.app.dependency_overrides[config_file] = lambda: path
    return client, path


def _rows(body: dict) -> dict:
    return {row["key"]: row for section in body["sections"] for row in section["settings"]}


def test_every_setting_shows_where_it_comes_from_and_secrets_stay_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("IMMICH_MEMORIES_OUTPUT__RESOLUTION", "720p")
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "garmin-private")
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "intervals-private")
    client, _ = _settings_client(
        tmp_path,
        monkeypatch,
        "immich:\n  api_key: a-very-secret-key\nadvanced:\n  llm:\n    model: file-model\n",
    )

    body = client.get("/api/v1/settings").json()
    rows = _rows(body)

    assert rows["immich.api_key"]["value"] == "***"
    assert "a-very-secret-key" not in str(body)
    for source in ("garmin", "intervals"):
        row = rows[f"tracks.{source}.api_key"]
        assert row["value"] == "***" and row["input"]["kind"] == "secret"
        assert f"{source}-private" not in str(body)
    assert (rows["llm.model"]["source"], rows["llm.model"]["editable"]) == ("file", False)
    assert rows["output.resolution"]["override"] == "IMMICH_MEMORIES_OUTPUT__RESOLUTION"
    assert rows["defaults.transition_duration"]["source"] == "default"


def test_settings_offer_and_remember_the_orientation_for_new_films(tmp_path, monkeypatch):
    client, _ = _settings_client(tmp_path, monkeypatch)
    url = "/api/v1/settings"
    key = "output.orientation"
    row = _rows(client.get(url).json())[key]
    assert row["value"] == "auto"
    assert row["input"]["kind"] == "choice"
    assert {choice["value"] for choice in row["input"]["choices"]} == {
        "auto",
        "landscape",
        "portrait",
        "square",
    }

    assert client.post(url, json={"values": {key: "portrait"}}).status_code == 200
    assert client.post(url, json={"values": {key: "diagonal"}}).status_code == 422
    saved = _rows(client.get(url).json())[key]
    assert (saved["value"], saved["source"]) == ("portrait", "database")
    set_config(None)


def test_a_saved_setting_goes_to_the_database_and_never_to_config_yaml(tmp_path, monkeypatch):
    client, path = _settings_client(tmp_path, monkeypatch)
    before = path.read_bytes()

    saved = client.post("/api/v1/settings", json={"values": {"output.resolution": "4k"}})
    refused = client.post("/api/v1/settings", json={"values": {"auth.allowed_emails": "[not json"}})

    assert saved.status_code == 200
    assert _rows(saved.json())["output.resolution"]["source"] == "database"
    assert path.read_bytes() == before
    assert refused.status_code == 422 and "not valid JSON" in refused.json()["detail"]
    set_config(None)


def test_a_cache_reports_its_size_and_clears_on_request(tmp_path):
    config = config_in(tmp_path)
    thumbs = config.cache.cache_path / "thumbnails"
    thumbs.mkdir(parents=True)
    client = api_client(config)
    from immich_memories.cache import ThumbnailCache

    ThumbnailCache(cache_dir=thumbs, max_size_mb=10).put("asset-1", "thumbnail", b"jpeg-bytes")

    before = {c["name"]: c for c in client.get("/api/v1/caches").json()}
    cleared = client.post("/api/v1/caches/thumbnail/clear").json()
    after = {c["name"]: c for c in client.get("/api/v1/caches").json()}

    assert before["thumbnail"]["items"] == 1 and cleared["removed"] == 1
    assert after["thumbnail"]["items"] == 0


def test_the_prepared_source_cache_reports_its_size_and_clears_on_request(tmp_path):
    from immich_memories.cache.prepared_source_bank import PreparedSourceBank

    config = config_in(tmp_path)
    bank = PreparedSourceBank(config.cache.cache_path / "prepared-sources", max_bytes=10**9)
    for index in range(2):
        segment = tmp_path / f"segment-{index}.mp4"
        segment.write_bytes(b"prepared segment bytes" * (index + 1))
        bank.keep(f"{index:064x}", segment, {"seconds": 3.0})
    client = api_client(config)

    before = {c["name"]: c for c in client.get("/api/v1/caches").json()}
    cleared = client.post("/api/v1/caches/prepared_source/clear").json()
    after = {c["name"]: c for c in client.get("/api/v1/caches").json()}

    assert before["prepared_source"]["items"] == 2
    assert before["prepared_source"]["bytes"] >= 66
    assert cleared == {"name": "prepared_source", "removed": 2}
    assert after["prepared_source"] == {"name": "prepared_source", "items": 0, "bytes": 0}
    # A cleared bank is a miss, never a broken entry: the next run prepares again.
    assert bank.take(f"{0:064x}", destination=lambda _facts: tmp_path / "out.mp4") is None


def test_only_the_caches_a_run_still_fills_are_listed_and_cleared(tmp_path):
    """The Analysis table and the old players' preview folder hold nothing a run reads (#1508)."""
    client = api_client(config_in(tmp_path))

    listed = [c["name"] for c in client.get("/api/v1/caches").json()]

    assert listed == ["video", "thumbnail", "prepared_source"]
    for retired in ("analysis", "preview"):
        assert client.post(f"/api/v1/caches/{retired}/clear").status_code == 422


def test_global_fade_default_can_be_saved_and_invalid_colours_are_refused(tmp_path, monkeypatch):
    client, _ = _settings_client(tmp_path, monkeypatch)
    assert (
        _rows(client.get("/api/v1/settings").json())["title_screens.fade_color"]["value"] == "blur"
    )

    saved = client.post("/api/v1/settings", json={"values": {"title_screens.fade_color": "black"}})
    assert saved.status_code == 200
    assert _rows(saved.json())["title_screens.fade_color"]["value"] == "black"
    refused = client.post("/api/v1/settings", json={"values": {"title_screens.fade_color": "blue"}})
    assert refused.status_code == 422
    assert (
        _rows(client.get("/api/v1/settings").json())["title_screens.fade_color"]["value"] == "black"
    )
    set_config(None)


def test_deployment_service_defaults_remain_editable_and_saved_settings_win(tmp_path, monkeypatch):
    monkeypatch.setenv("IMMICH_MEMORIES_DEPLOYMENT_TIER", "basic")
    defaults = {
        "IMMICH_MEMORIES_DEPLOYMENT_INFERENCE_URL": "http://inference:8092",
        "IMMICH_MEMORIES_DEPLOYMENT_CAPTION_URL": "http://captioner:8092/v1",
        "IMMICH_MEMORIES_DEPLOYMENT_READER_URL": "http://reader.example.lan:8000/v1",
        "IMMICH_MEMORIES_DEPLOYMENT_READER_MODEL": "default-served-model",
        "IMMICH_MEMORIES_DEPLOYMENT_READER_ENABLED": "true",
    }
    for name, value in defaults.items():
        monkeypatch.setenv(name, value)
    client, path = _settings_client(tmp_path, monkeypatch)
    before = path.read_bytes()
    rows = _rows(client.get("/api/v1/settings").json())
    assert rows["inference.facts_base_url"]["value"] == "http://inference:8092"
    assert rows["llm.model"]["value"] == "default-served-model"
    changes = {
        "inference.facts_base_url": "http://192.168.1.50:8092",
        "editorial.preparation.caption_base_url": "http://192.168.1.50:8092/v1",
        "llm.base_url": "https://reader.example.net/v1",
        "llm.model": "another-served-model",
        "llm.enabled": False,
    }
    assert all(rows[key]["editable"] and rows[key]["source"] == "default" for key in changes)

    saved = client.post("/api/v1/settings", json={"values": changes})

    assert saved.status_code == 200
    reloaded = _rows(client.get("/api/v1/settings").json())
    assert all(reloaded[key]["source"] == "database" for key in changes)
    assert {key: reloaded[key]["value"] for key in changes} == changes
    assert path.read_bytes() == before
    set_config(None)


def test_legacy_tier_in_saved_settings_is_refused(tmp_path, monkeypatch):
    from immich_memories.config.loader import Config
    from immich_memories.db import open_store
    from immich_memories.settings_store import SettingsStore

    _, path = _settings_client(tmp_path, monkeypatch)
    config = Config.from_yaml(path, stored={})
    store = open_store(config)
    try:
        SettingsStore(store, None).save({"tier": "nas"})
    finally:
        store.engine.dispose()
    with pytest.raises(ValueError, match="tier 'nas' is now called 'basic': set tier: basic"):
        Config.from_yaml(path)
    set_config(None)


def test_the_settings_page_names_what_loading_the_config_warns_about(tmp_path, monkeypatch):
    client, _ = _settings_client(
        tmp_path,
        monkeypatch,
        "advanced:\n  analysis:\n    optimal_clip_duration: 5\n  llm:\n    model: served-model\n",
    )

    warnings = client.get("/api/v1/settings/warnings").json()["warnings"]

    assert any("analysis.optimal_clip_duration is no longer supported" in w for w in warnings)
    assert any("advanced.llm.enabled is false" in w for w in warnings)
    assert "served-model" not in str(warnings)
    set_config(None)


def test_preflight_runs_every_check_and_answers_one_row_each(tmp_path, monkeypatch):
    from immich_memories.preflight import CheckResult, CheckStatus

    rows = [
        CheckResult("Immich", CheckStatus.ERROR, "Cannot reach Immich", "Check immich.url"),
        CheckResult("LLM", CheckStatus.SKIPPED, "Not configured"),
    ]
    # WHY: the real checks call Immich and the reader over the network.
    monkeypatch.setattr("immich_memories.preflight.run_preflight_checks", lambda _config: rows)
    client = api_client(config_in(tmp_path))

    answer = client.get("/api/v1/preflight").json()

    assert answer == [
        {
            "name": "Immich",
            "status": "error",
            "message": "Cannot reach Immich",
            "details": "Check immich.url",
        },
        {"name": "LLM", "status": "skipped", "message": "Not configured", "details": None},
    ]


def test_preflight_refuses_a_request_another_site_sent(tmp_path, monkeypatch):
    """A visited page must not make this server call Immich and the reader on a loop."""
    ran = []
    # WHY: the real checks call Immich and the reader over the network.
    monkeypatch.setattr(
        "immich_memories.preflight.run_preflight_checks", lambda _config: ran.append(1) or []
    )
    client = api_client(config_in(tmp_path))

    answer = client.get("/api/v1/preflight", headers={"Sec-Fetch-Site": "cross-site"})

    assert answer.status_code == 403
    assert ran == []
