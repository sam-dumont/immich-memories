"""A worker address that is not a render worker says so (#3212).

The inference server's root answers /health too, without the render worker's versions.
Calling that a version mismatch sent people looking for an upgrade that wasn't missing.
"""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest

from immich_memories import __version__
from immich_memories.config.models.render import RenderWorkerConfig
from immich_memories.generate import GenerationError
from immich_memories.processing.remote_render import RemoteRenderClient

WORKER_TOKEN = uuid4().hex


@pytest.mark.parametrize(
    ("health", "says"),
    [
        ({"status": "ok"}, "does not point at a render worker"),
        ({"app_version": "old", "contract_version": 4, "ready": True}, "version differs"),
        ({"app_version": __version__, "contract_version": 3, "ready": True}, "version differs"),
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
