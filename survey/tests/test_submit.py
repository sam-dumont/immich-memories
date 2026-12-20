from __future__ import annotations

import base64
import json
import logging

import pytest

from tests.conftest import valid_body

JSON = {"content-type": "application/json"}


async def test_valid_submission_is_stored(env):
    res = await env.submit()
    assert res.status_code == 200
    assert len(env.store.rows) == 1
    assert env.store.rows[0].features == ["people", "period"]


async def test_bad_altcha_is_refused(env):
    res = await env.submit(altcha_payload="not-a-payload")
    assert res.status_code == 400
    assert env.store.rows == []


async def test_tampered_challenge_is_refused(env):
    payload = json.loads(base64.b64decode(await env.solved()))
    payload["challenge"]["parameters"]["data"]["t"] = 1
    forged = base64.b64encode(json.dumps(payload).encode()).decode()
    assert (await env.submit(altcha_payload=forged)).status_code == 400


async def test_replayed_solution_is_refused(env):
    payload = await env.solved()
    assert (await env.submit(altcha_payload=payload)).status_code == 200
    assert (await env.submit(altcha_payload=payload)).status_code == 400
    assert len(env.store.rows) == 1


async def test_expired_challenge_is_refused():
    from dataclasses import replace

    from tests.conftest import BASE, Env

    expired = Env(replace(BASE, challenge_ttl_s=-5))  # expiry is checked against the wall clock
    assert (await expired.submit()).status_code == 400
    assert expired.store.rows == []


async def test_honeypot_looks_like_success_and_stores_nothing(env):
    res = await env.submit(website="http://spam.example")
    assert res.status_code == 200
    assert env.store.rows == []


async def test_too_fast_looks_like_success_and_stores_nothing(env):
    res = await env.submit(wait=2.0)
    assert res.status_code == 200
    assert env.store.rows == []


@pytest.mark.parametrize(
    "over",
    [
        {"source": "elsewhere"},
        {"interface": "tui"},
        {"uses_scheduler": "maybe"},
        {"features": ["not_a_feature"]},
        {"version": "1.0; DROP TABLE"},
        {"liked_most": "x" * 2001},
        {"extra_field": "nope"},
        {"install_tier": "lite"},
        {"music_generation": "maybe"},
        {"cpu_cores": "12"},
        {"gpu": "RTX 4090"},
        {"gpu": "yes"},  # the old yes/no question is gone
        {"gpu": "VideoToolbox"},
        {"ram": "16"},
        {"runs_on": "Windows 11 23H2"},
        {"features": ["music"]},
        {"uses_other_interface": "yes"},
    ],
)
async def test_invalid_values_are_rejected(env, over):
    res = await env.submit(**over)
    assert res.status_code == 422
    assert env.store.rows == []


async def test_missing_field_is_rejected(env):
    body = valid_body()
    del body["interface"]
    res = await env.http.post("/api/responses", json={**body, "altcha": await env.solved()})
    assert res.status_code == 422


async def test_oversized_body_is_refused_before_parsing(env):
    res = await env.http.post("/api/responses", content=b"{" + b" " * 20_000 + b"}", headers=JSON)
    assert res.status_code == 413


async def test_oversized_chunked_body_is_refused(env):
    async def chunks():
        for _ in range(40):
            yield b" " * 1024

    res = await env.http.post("/api/responses", content=chunks(), headers=JSON)
    assert res.status_code == 413


async def test_rate_limit_answers_429_with_a_kind_message(tight_env):
    codes = [(await tight_env.submit()).status_code for _ in range(4)]
    assert 429 in codes
    last = await tight_env.submit()
    assert "resting" in last.json()["error"]


async def test_nothing_ip_like_reaches_the_row_or_the_logs(env, caplog):
    caplog.set_level(logging.DEBUG)
    res = await env.submit()
    headers = {"x-forwarded-for": "203.0.113.77", "user-agent": "SecretAgent/9"}
    await env.http.get("/api/challenge", headers=headers)
    assert res.status_code == 200
    haystack = repr(env.store.rows) + caplog.text
    for needle in ("198.51.100.23", "203.0.113.77", "SecretAgent"):
        assert needle not in haystack
    assert "set-cookie" not in res.headers


async def test_proxy_header_never_changes_the_rate_limit_key():
    # Every request shares the peer address, so spoofed XFF values must not buy new buckets.
    from dataclasses import replace

    from tests.conftest import BASE, Env

    tight = Env(replace(BASE, challenge_burst=2, challenge_per_minute=0.01))
    for i in range(3):
        res = await tight.http.get("/api/challenge", headers={"x-forwarded-for": f"10.0.0.{i}"})
    assert res.status_code == 429


async def test_page_renders_every_feature_and_sets_no_cookie(env):
    from app.features import FEATURES

    res = await env.http.get("/")
    assert res.status_code == 200
    assert all(f'value="{slug}"' in res.text for slug in FEATURES)
    assert "set-cookie" not in res.headers
    assert "script-src 'self'" in res.headers["content-security-policy"]


async def test_setup_buckets_are_stored_and_unknown_is_accepted(env):
    assert (await env.submit()).status_code == 200
    unknown = dict.fromkeys(
        ("install_tier", "music_generation", "cpu_cores", "gpu", "ram", "runs_on"), "unknown"
    )
    assert (await env.submit(**unknown)).status_code == 200
    first, second = env.store.rows
    assert (first.install_tier, first.cpu_cores, first.ram, first.runs_on) == (
        "gpu",
        "9_16",
        "17_32",
        "docker",
    )
    assert second.gpu == "unknown"


async def test_a_submission_without_setup_fields_is_unknown_not_an_error(env):
    body = {k: v for k, v in valid_body().items() if k not in ("install_tier", "ram")}
    await env.http.get("/api/challenge")
    res = await env.http.post("/api/responses", json={**body, "altcha": "x"})
    assert res.status_code == 400  # passes validation, stops at the anti-bot check
    assert env.store.rows == []


async def test_the_page_renders_the_setup_pickers_with_unknown_checked(env):
    from app.setup_fields import SETUP_FIELDS

    text = (await env.http.get("/")).text
    for name, (_, options) in SETUP_FIELDS.items():
        assert all(f'name="setup-{name}" value="{slug}"' in text for slug in options)
        assert f'name="setup-{name}" value="unknown" checked' in text


async def test_csp_lets_the_widget_start_its_worker_and_nothing_else_leaves(env):
    csp = (await env.http.get("/")).headers["content-security-policy"]
    assert "worker-src 'self' blob:" in csp
    assert "child-src 'self' blob:" in csp
    assert "default-src 'none'" in csp
    assert "http" not in csp
