"""Refusals are counted by a fixed reason, and served on their own port; nothing a client wrote
becomes a label, and the public app never answers /metrics."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import socket
from dataclasses import replace

import pytest
from app.config import ConfigError, Settings
from app.metrics import Metrics, Reason, Scope
from app.metrics_server import start_metrics_server
from app.ratelimit import RateLimiter
from app.serve import build_config

from tests.conftest import BASE, Env

JSON = {"content-type": "application/json"}


def samples(text: str) -> dict[str, float]:
    """name{labels} -> value for every sample line of an exposition body."""
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, value = line.rsplit(" ", 1)
            out[name] = float(value)
    return out


def refusals(env: Env) -> dict[str, float]:
    return {
        re.sub(r"^survey_refusals_total\{(.*)\}$", r"\1", name): value
        for name, value in samples(env.app.metrics.render()).items()
        if name.startswith("survey_refusals_total") and value
    }


def test_every_reason_is_a_series_from_the_start_so_rates_have_a_zero_to_start_from():
    body = Metrics().render()
    for reason in Reason:
        assert f'reason="{reason.value}"' in body
    assert "survey_answers_stored_total 0" in body
    assert "survey_challenges_issued_total 0" in body
    assert "# TYPE survey_refusals_total counter" in body


def test_a_reason_that_is_not_in_the_enum_cannot_be_counted():
    with pytest.raises(ValueError):
        Metrics().refuse("curl/8.0")  # type: ignore[arg-type]


def test_scope_is_only_for_rate_limits():
    metrics = Metrics()
    metrics.refuse(Reason.RATE_LIMITED, Scope.CLIENT)
    with pytest.raises(ValueError):
        metrics.refuse(Reason.BAD_JSON, Scope.CLIENT)
    with pytest.raises(ValueError):
        metrics.refuse(Reason.RATE_LIMITED)
    assert 'reason="rate_limited",scope="client"} 1' in metrics.render()


async def test_cross_site_and_wrong_type_are_counted(env):
    await env.http.post("/api/responses", content=b"{}", headers={**JSON, "origin": "http://evil"})
    await env.http.post("/api/responses", content=b"x", headers={"content-type": "text/plain"})
    assert refusals(env) == {'reason="bad_origin"': 1, 'reason="bad_content_type"': 1}


async def test_body_and_challenge_refusals_are_counted(env):
    async def post(content: bytes):
        return await env.http.post("/api/responses", content=content, headers=JSON)

    await post(b"x" * (BASE.max_body_bytes + 1))
    await post(b"not json")
    await post(b"[]")
    await post(json.dumps({"altcha": "junk"}).encode())
    assert refusals(env) == {
        'reason="too_large"': 1,
        'reason="bad_json"': 2,
        'reason="bad_challenge"': 1,
    }


async def test_replay_honeypot_too_fast_and_schema_are_counted(env):
    payload = await env.solved()
    await env.submit(altcha_payload=payload)
    await env.submit(altcha_payload=payload)
    await env.submit(website="http://spam.example")
    await env.submit(wait=1.0)
    await env.submit(source="nope")
    assert refusals(env) == {
        'reason="replayed"': 1,
        'reason="honeypot"': 1,
        'reason="too_fast"': 1,
        'reason="invalid_answer"': 1,
    }


async def test_a_bad_proof_is_counted(env):
    payload = json.loads(base64.b64decode(await env.solved()))
    payload["solution"]["counter"] = 0 if payload["solution"]["counter"] else 1
    forged = base64.b64encode(json.dumps(payload).encode()).decode()
    await env.submit(altcha_payload=forged)
    assert refusals(env) == {'reason="bad_proof"': 1}


async def test_stored_answers_and_issued_challenges_are_counted(env):
    assert (await env.submit()).status_code == 200
    counts = samples(env.app.metrics.render())
    assert counts["survey_answers_stored_total"] == 1
    assert counts["survey_challenges_issued_total"] == 1
    assert refusals(env) == {}


async def test_rate_limits_are_counted_by_scope(tight_env):
    for _ in range(4):
        await tight_env.http.post("/api/responses", content=b"{}", headers=JSON)
    assert refusals(tight_env) == {
        'reason="rate_limited",scope="client"': 2,
        'reason="bad_challenge"': 2,
    }


async def test_the_wider_blocks_are_counted_by_their_own_scope(env, monkeypatch):
    payload = await env.solved()
    monkeypatch.setattr(RateLimiter, "allow_attempt", lambda *_: False)
    await env.http.post("/api/responses", content=b"{}", headers=JSON)
    monkeypatch.undo()
    monkeypatch.setattr(RateLimiter, "allow_blocks", lambda *_: False)
    await env.http.get("/api/challenge")
    await env.submit(altcha_payload=payload)
    assert refusals(env) == {
        'reason="rate_limited",scope="attempt_block"': 1,
        'reason="rate_limited",scope="block"': 2,
    }


async def test_the_daily_cap_is_counted():
    env = Env(replace(BASE, daily_cap=1, daily_per_block=100))
    await env.submit()
    await env.submit()
    assert refusals(env) == {'reason="daily_cap"': 1}


async def test_a_block_over_its_quota_is_counted():
    env = Env(replace(BASE, daily_per_block=1))
    await env.submit()
    await env.submit()
    assert refusals(env) == {'reason="block_quota"': 1}


async def test_a_failing_store_is_counted(env):
    async def boom(*_):
        raise RuntimeError("db down")

    env.store.first_use = boom
    assert (await env.submit()).status_code == 503
    assert refusals(env) == {'reason="store_failed"': 1}


async def test_the_public_app_has_no_metrics_page(env):
    for path in ("/metrics", "/metrics/", "/static/metrics"):
        assert (await env.http.get(path)).status_code == 404


async def test_an_oversized_header_block_is_counted(env):
    res = await env.http.get("/healthz", headers={"x-pad": "a" * 20_000})
    assert res.status_code == 431
    assert refusals(env) == {'reason="header_too_large"': 1}


async def raw(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    data = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return data


@pytest.fixture
async def served():
    metrics = Metrics()
    metrics.refuse(Reason.BAD_JSON)
    server = await start_metrics_server(metrics, "127.0.0.1", 0, timeout_s=0.3)
    yield metrics, server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()


async def test_the_metrics_port_serves_the_exposition_on_get_metrics(served):
    _, port = served
    data = await raw(port, b"GET /metrics HTTP/1.1\r\nHost: x\r\n\r\n")
    head, _, body = data.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    assert b"text/plain; version=0.0.4" in head
    assert b'survey_refusals_total{reason="bad_json"} 1' in body


@pytest.mark.parametrize(
    "request_line",
    [
        b"GET / HTTP/1.1",
        b"POST /metrics HTTP/1.1",
        b"GET /metrics/x HTTP/1.1",
        b"GET /api/challenge HTTP/1.1",
    ],
)
async def test_the_metrics_port_answers_nothing_else(served, request_line):
    _, port = served
    data = await raw(port, request_line + b"\r\nHost: x\r\n\r\n")
    assert data.startswith(b"HTTP/1.1 404")


async def test_the_metrics_port_drops_an_oversized_or_stalled_request(served):
    _, port = served
    assert await raw(port, b"GET /metrics HTTP/1.1\r\n" + b"X: " + b"a" * 9000 + b"\r\n\r\n") == b""
    assert await raw(port, b"GET /metrics HT") == b""  # never finishes: closed after the timeout


async def test_the_metrics_server_starts_with_the_app_and_stops_with_it():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = Env(replace(BASE, metrics_port=port, host="127.0.0.1"))
    async with env.app.router.lifespan_context(env.app):
        assert b"200" in (await raw(port, b"GET /metrics HTTP/1.1\r\n\r\n"))[:20]
    with pytest.raises(OSError):
        await raw(port, b"GET /metrics HTTP/1.1\r\n\r\n")


def test_the_metrics_port_has_a_default_and_a_range(monkeypatch):
    monkeypatch.delenv("SURVEY_METRICS_PORT", raising=False)
    assert Settings.from_env().metrics_port == 9100
    monkeypatch.setenv("SURVEY_METRICS_PORT", "70000")
    with pytest.raises(
        ConfigError, match="SURVEY_METRICS_PORT must be a whole number from 1 to 65535"
    ):
        Settings.from_env()


def test_the_metrics_port_cannot_be_the_public_port():
    with pytest.raises(ConfigError, match="SURVEY_METRICS_PORT"):
        build_config({"SURVEY_PORT": "8000", "SURVEY_METRICS_PORT": "8000"})
    assert build_config({"SURVEY_PORT": "8000", "SURVEY_METRICS_PORT": "9100"}).port == 8000
