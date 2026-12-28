"""The outline model is a download of its own, and an install without it is whole."""

from __future__ import annotations

import hashlib
import urllib.error
from dataclasses import replace

import pytest
from click.testing import CliRunner

from immich_memories import pinned_download
from immich_memories.cli import main, models_cmd
from immich_memories.config.loader import Config
from immich_memories.model_acquisition import acquisition_plan
from immich_memories.pinned_models import BODY_OUTLINES
from immich_memories.web import model_routes
from tests.web_api_fixtures import api_client, config_in

pytestmark = pytest.mark.usefixtures("effects_on")


def _outlines(config: Config):
    return [item for item in acquisition_plan(config) if item.artifact == BODY_OUTLINES]


@pytest.fixture
def config(tmp_path) -> Config:
    config = config_in(tmp_path)
    config.triage.encoder = str(tmp_path / "models/encoder.onnx")
    return config


@pytest.fixture
def fetch(config, monkeypatch):
    # WHY: the other files are no part of this, and are hundreds of megabytes.
    monkeypatch.setattr(models_cmd, "acquisition_plan", lambda *_a, **_k: _outlines(config))
    return lambda: CliRunner().invoke(main, ["models", "fetch", "--no-detectors"])


def test_it_is_fetched_beside_the_encoder_unless_effects_are_off(config, tmp_path):
    [item] = _outlines(config)
    assert item.optional and item.destination.parent == tmp_path / "models"
    config.effects.enabled = False
    assert _outlines(config) == []


@pytest.mark.parametrize(
    "answer", [urllib.error.URLError("no route to host"), b"not the file that was pinned"]
)
def test_a_download_that_fails_leaves_no_file_and_the_fetch_goes_on(
    fetch, monkeypatch, tmp_path, answer
):
    def stream(_url, destination, **_limits):
        if isinstance(answer, Exception):
            raise answer
        destination.write_bytes(answer)
        return hashlib.sha256(answer).hexdigest()

    # WHY: the network.
    monkeypatch.setattr(pinned_download, "_stream_with_retries", stream)
    result = fetch()

    assert result.exit_code == 0, result.output
    assert "left out, films are made without it" in result.output
    assert not list(tmp_path.rglob("*.onnx*"))


def test_an_install_without_it_is_ready_and_one_without_the_encoder_is_not(config, monkeypatch):
    client = api_client(config)
    [item] = _outlines(config)
    for optional in (True, False):
        plan = [replace(item, optional=optional)]
        # WHY: the other files are no part of this.
        monkeypatch.setattr(model_routes, "acquisition_plan", lambda _config, plan=plan: plan)
        status = client.get("/api/v1/models").json()
        assert [row["ready"] for row in status["artifacts"]] == [False]
        assert status["ready"] is optional
