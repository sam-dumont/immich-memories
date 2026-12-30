"""A worker address that is not a render worker says so (#3212).

The inference server's root answers /health too, without the render worker's versions.
Calling that a version mismatch sent people looking for an upgrade that wasn't missing.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest

from immich_memories import __version__, generate_render
from immich_memories.config import Config
from immich_memories.config.models.render import RenderWorkerConfig
from immich_memories.generate import GenerationError, GenerationParams
from immich_memories.processing import remote_render
from immich_memories.processing.remote_render import RemoteRenderClient
from immich_memories.processing.remote_render_plan import (
    OLDEST_CONTRACT_VERSION,
    RENDER_CONTRACT_VERSION,
)

WORKER_TOKEN = uuid4().hex


@pytest.mark.parametrize(
    ("health", "says"),
    [
        ({"status": "ok"}, "does not point at a render worker"),
        (
            {"app_version": "old", "contract_version": RENDER_CONTRACT_VERSION, "ready": True},
            "update the older one",
        ),
        (
            {
                "app_version": "0.1.0",
                "contract_version": OLDEST_CONTRACT_VERSION - 1,
                "ready": True,
            },
            "worker is too old for the app: update the render worker",
        ),
        (
            {"app_version": "99.0.0", "contract_version": RENDER_CONTRACT_VERSION, "ready": True},
            "app is older than the render worker: update the app",
        ),
        (
            {
                "app_version": __version__,
                "contract_version": RENDER_CONTRACT_VERSION + 1,
                "ready": True,
            },
            "app is older than the render worker: update the app",
        ),
    ],
)
def test_an_address_that_is_not_a_render_worker_is_named_as_such(health, says):
    settings = RenderWorkerConfig(
        worker_base_url="https://worker.example.com", worker_token=WORKER_TOKEN
    )
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=health))
    # WHY: the worker's /health answer is the boundary; no worker or network here.
    with (
        httpx.Client(transport=transport) as http,
        pytest.raises(GenerationError, match=says),
    ):
        RemoteRenderClient(settings, client=http).health()


@pytest.mark.parametrize(
    ("version", "contract"),
    [
        ("1.3.0", OLDEST_CONTRACT_VERSION),
        ("1.2.0rc5", OLDEST_CONTRACT_VERSION),
        ("1.2.0rc5", RENDER_CONTRACT_VERSION),
    ],
)
def test_an_older_worker_still_makes_films(monkeypatch, version, contract):
    # WHY: a checkout without its tags calls itself 0.1, which is older than any worker.
    monkeypatch.setattr(remote_render, "__version__", "1.3.0")
    health = {"app_version": version, "contract_version": contract, "ready": True}
    settings = RenderWorkerConfig(
        worker_base_url="https://worker.example.com", worker_token=WORKER_TOKEN
    )
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=health))
    # WHY: the worker's /health answer is the boundary; no worker or network here.
    with httpx.Client(transport=transport) as http:
        assert RemoteRenderClient(settings, client=http).health() == health


@pytest.mark.parametrize("fallback", [False, True])
def test_a_worker_two_contracts_behind_stops_the_film_or_renders_it_here(
    monkeypatch, caplog, fallback
):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        health = {
            "app_version": __version__,
            "contract_version": OLDEST_CONTRACT_VERSION - 1,
            "ready": True,
        }
        return httpx.Response(200, json=health)

    real_client = httpx.Client
    # WHY: an older worker's /health answer is the boundary; no worker or network here.
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(answer), **kw)
    )
    # WHY: the local render needs FFmpeg and real files; only the choice of it is tested.
    monkeypatch.setattr(generate_render, "render_local", lambda *_args: "rendered here")
    settings = RenderWorkerConfig(
        worker_base_url="https://worker.example.com",
        worker_token=WORKER_TOKEN,
        fallback_to_local=fallback,
    )
    params = GenerationParams(
        clips=[], output_path=Path("film.mp4"), config=Config(render=settings)
    )

    def film():
        return generate_render.render_base(
            params, params.output_path, Path(), MagicMock(), MagicMock(), MagicMock(), {}
        )

    if fallback:
        assert film() == "rendered here"
        assert "rendered here. The render worker is too old for the app" in caplog.text
    else:
        with pytest.raises(GenerationError, match="update the render worker"):
            film()
    assert asked == ["/health"]
