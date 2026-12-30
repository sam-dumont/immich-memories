"""What the app knows of a render worker before it plans a film for it."""

from __future__ import annotations

import logging

import httpx
import pytest

from immich_memories.config.loader import Config
from immich_memories.processing import render_worker_abilities as abilities
from immich_memories.processing.render_worker_abilities import draws_effects, worker_abilities


@pytest.fixture
def worker(monkeypatch):
    """A worker that answers with `said`, or not at all; `asked` counts the questions."""

    class Worker:
        said: dict | None = {"contract_version": 4, "effects": ["wall"], "effects_machine": "gpu"}
        asked = 0

        def answer(self, request: httpx.Request) -> httpx.Response:
            self.asked += 1
            if self.said is None:
                raise httpx.ConnectError("nobody there", request=request)
            return httpx.Response(200, json=self.said)

    here, real = Worker(), httpx.Client
    # WHY: the worker's /health answer is the boundary; no worker or network here.
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(here.answer), **kw)
    )
    return here


def _config(**effects) -> Config:
    return Config(
        effects={"enabled": True} | effects,
        render={"worker_base_url": "https://worker.example.com", "worker_token": "t" * 32},
    )


def test_a_worker_is_asked_once_for_a_while(worker, monkeypatch):
    config = _config()
    now = [100.0]
    monkeypatch.setattr(abilities.time, "monotonic", lambda: now[0])

    able = worker_abilities(config.render)
    assert able.draws("wall") and not able.draws("cloud")
    assert able.on_gpu
    assert draws_effects(config)
    assert worker.asked == 1

    now[0] += 601
    worker.said = {"contract_version": 3}
    assert not draws_effects(config)
    assert worker.asked == 2


@pytest.mark.parametrize("said", [None, {"status": "ok"}])
def test_a_worker_that_does_not_answer_counts_as_a_plain_processor(
    worker, monkeypatch, said, caplog
):
    worker.said = said
    now = [100.0]
    monkeypatch.setattr(abilities.time, "monotonic", lambda: now[0])

    with caplog.at_level(logging.INFO):
        able = worker_abilities(_config().render)

    assert able.draws("wall") and not able.on_gpu
    ours = [row.getMessage() for row in caplog.records if row.name.startswith("immich_memories")]
    assert len(ours) == 1
    assert "worker.example.com" not in ours[0]
    now[0] += 61
    worker.said = {"contract_version": 4, "effects": []}
    assert not worker_abilities(_config().render).draws_any


def test_nobody_is_asked_for_a_film_without_effects_or_without_a_worker(worker):
    assert not draws_effects(_config(enabled=False))
    assert draws_effects(Config(effects={"enabled": True}))
    assert worker.asked == 0
