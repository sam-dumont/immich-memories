"""Attacks on the service, one test per finding of the security review.

The threat model: the code is public and the attacker sends arbitrary HTTP from many addresses,
so nothing here relies on what the browser does.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
from dataclasses import replace

import altcha
import pytest
from app.config import Settings
from app.main import create_app

from tests.conftest import BASE, TEST_KEY, Env, valid_body

JSON = {"content-type": "application/json"}


def garbage_proof(challenge_json: dict) -> str:
    """A signed challenge with a wrong solution: passes the cheap checks, fails the proof."""
    challenge = altcha.Challenge.from_dict(challenge_json)
    solution = altcha.Solution(counter=0, derived_key="00" * 32)
    return altcha.Payload(challenge, solution).to_base64()


@pytest.fixture
def derive_calls(monkeypatch):
    """Counts the expensive key derivations the server runs."""
    calls = []
    real = altcha.derive_key_pbkdf2

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(altcha, "derive_key_pbkdf2", spy)
    return calls


# C2: the HMAC key


@pytest.mark.parametrize(
    "key",
    [
        "",
        "generate-with-openssl-rand-hex-32",
        "changeme" * 8,
        "short",
        "ab12" * 8,  # hex but only 16 bytes
        "a" * 64,  # long, no entropy
        "x" * 40,
        "0123456789abcdef" * 4,  # 64 hex chars, but a repeating pattern
        "abcdefghijklmnopqrstuvwxyz012345",  # sequential
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",  # sequential, long enough
        "0123456789abcdef0123456789abcdef0123456789abcdef01234567",  # truncated repeat
        "fedcba9876543210" * 4,  # descending, periodic
        "Zk3p9Qw7LmX2vB8nR4tY6uH1cJ5dF0gA-sE_oIq+",  # varied, but under 32 random bytes
    ],
)
def test_weak_or_placeholder_hmac_keys_are_refused_at_startup(key):
    with pytest.raises(RuntimeError):
        create_app(replace(BASE, altcha_hmac_key=key))


@pytest.mark.parametrize(
    "key",
    [
        TEST_KEY,
        "Sv7zBYGinD3eCwfALrGvL49S8QGXNuxxfTSN7DLCVF0",  # secrets.token_urlsafe(32)
        "c1Vf0uQm8rJt4W2eH9bZxKd5Ly7NpAaSgO3iXvRE6Yw=",  # base64 of 32 random bytes
    ],
)
def test_strong_keys_are_accepted(key):
    create_app(replace(BASE, altcha_hmac_key=key))


# C1 / L5: the client address


def test_settings_no_longer_have_an_app_level_proxy_switch():
    assert not hasattr(Settings(), "trust_proxy")


async def test_xff_cannot_pick_the_submit_key():
    tight = Env(replace(BASE, submit_burst=1, submit_per_minute=0.01))
    codes = []
    for i in range(3):
        res = await tight.http.post(
            "/api/responses", json=valid_body(), headers={"x-forwarded-for": f"203.0.113.{i}"}
        )
        codes.append(res.status_code)
    assert codes[1:] == [429, 429]


# H1: cheap checks first, failures recorded, proof of work bounded


async def test_a_garbage_proof_is_derived_once_and_then_refused_cheaply(env, derive_calls):
    proof = garbage_proof((await env.http.get("/api/challenge")).json())
    assert (await env.submit(altcha_payload=proof)).status_code == 400
    after_first = len(derive_calls)
    assert after_first == 1
    for _ in range(5):
        assert (await env.submit(altcha_payload=proof)).status_code == 400
    assert len(derive_calls) == after_first


async def test_a_bad_signature_costs_no_derivation_and_burns_no_store_row(env, derive_calls):
    data = (await env.http.get("/api/challenge")).json()
    data["signature"] = "0" * 64
    assert (await env.submit(altcha_payload=garbage_proof(data))).status_code == 400
    assert derive_calls == []
    assert env.store.used == set()


async def test_proof_of_work_saturation_answers_resting_not_a_hang(monkeypatch):
    busy = Env(replace(BASE, pow_slots=1, pow_wait_s=0.1, submit_burst=50))
    first, second = await busy.solved(), await busy.solved()
    release = threading.Event()
    real = altcha.derive_key_pbkdf2

    def slow(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(altcha, "derive_key_pbkdf2", slow)

    async def free_the_slot():
        await asyncio.sleep(0.6)
        release.set()

    a, b, _ = await asyncio.gather(
        busy.submit(altcha_payload=first),
        busy.submit(altcha_payload=second),
        free_the_slot(),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 503]
    assert "resting" in (a if a.status_code == 503 else b).json()["error"]


# H2: the daily cap


async def test_daily_cap_answers_resting_and_stores_nothing_more():
    capped = Env(replace(BASE, daily_cap=2))
    codes = [(await capped.submit()).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    assert len(capped.store.rows) == 2
    last = await capped.submit()
    assert "resting" in last.json()["error"]


def test_the_default_daily_cap_is_2000():
    assert Settings().daily_cap == 2000


# H3 / M1: the limiter keys and bounds are in test_ratelimit.py; the app-level view here


async def test_rotating_inside_one_ipv6_64_shares_one_bucket():
    tight = Env(replace(BASE, submit_burst=1, submit_per_minute=0.01))
    codes = []
    for host in ("::1", "::2", "::dead:beef", ":aaaa:bbbb:cccc:dddd"):
        client = tight.client(f"2001:db8:0:7{host}")
        codes.append((await client.post("/api/responses", json=valid_body())).status_code)
    assert 429 in codes[1:] and codes[1:].count(429) == 3


# M2: replay set lives in the store


def test_challenges_live_twenty_minutes():
    assert Settings().challenge_ttl_s == 20 * 60


async def test_replay_is_refused_by_the_store_not_by_process_memory(env):
    proof = await env.solved()
    assert (await env.submit(altcha_payload=proof)).status_code == 200
    # A restart is a new app over the same store: nothing is left in the process.
    restarted = Env(BASE, env.store)
    assert (await restarted.submit(altcha_payload=proof)).status_code == 400
    assert len(env.store.rows) == 1


# M5: cross-origin posts


async def test_text_plain_is_refused_with_415(env):
    res = await env.http.post(
        "/api/responses",
        content=json.dumps({**valid_body(), "altcha": "x"}),
        headers={"content-type": "text/plain"},
    )
    assert res.status_code == 415
    assert env.store.rows == []


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://survey.test.evil"])
async def test_a_foreign_origin_is_refused_with_403(env, origin):
    res = await env.http.post(
        "/api/responses", json={**valid_body(), "altcha": "x"}, headers={"origin": origin}
    )
    assert res.status_code == 403


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
async def test_a_cross_site_fetch_metadata_is_refused_on_both_endpoints(env, site):
    headers = {"sec-fetch-site": site}
    res = await env.http.post("/api/responses", json=valid_body(), headers=headers)
    assert res.status_code == 403
    assert (await env.http.get("/api/challenge", headers=headers)).status_code == 403


async def test_the_real_browser_shape_still_works(env):
    headers = {"origin": "http://survey.test", "sec-fetch-site": "same-origin"}
    assert (await env.http.get("/api/challenge", headers=headers)).status_code == 200
    env.http.headers.update(headers)
    assert (await env.submit()).status_code == 200


# L1 / L2 / L3: hostile bodies


async def test_deeply_nested_json_is_a_4xx_without_a_traceback(env):
    body = b"[" * 8000 + b"]" * 8000
    res = await env.http.post("/api/responses", content=body, headers=JSON)
    assert 400 <= res.status_code < 500
    assert "Traceback" not in res.text


async def test_deeply_nested_proof_is_a_400(env):
    nested = base64.b64encode(b"[" * 3000 + b"]" * 3000).decode()
    res = await env.submit(altcha_payload=nested)
    assert res.status_code == 400


async def test_an_unexpected_error_is_a_plain_500_and_logs_only_its_type(env, caplog, monkeypatch):
    def boom(*_):
        raise ValueError("secret 198.51.100.23 detail")

    monkeypatch.setattr("app.main.Captcha.precheck", boom)
    caplog.set_level(logging.DEBUG)
    res = await env.submit(altcha_payload="x")
    assert res.status_code == 500
    assert "198.51.100.23" not in res.text and "Traceback" not in res.text
    assert "198.51.100.23" not in caplog.text
    assert "ValueError" in caplog.text


@pytest.mark.parametrize("bad", ["a\x00b", "a\x01b", "a\x1bb", "a\ud800b", "a\rb"])
async def test_control_characters_are_422_before_any_proof_work(env, derive_calls, bad):
    body = {**valid_body(), "liked_most": bad, "altcha": await env.solved()}
    # ensure_ascii escapes the lone surrogate, which httpx's own json= cannot encode
    res = await env.http.post("/api/responses", content=json.dumps(body), headers=JSON)
    assert res.status_code == 422
    assert derive_calls == []


async def test_newlines_and_tabs_are_kept(env):
    assert (await env.submit(hurdles="line one\n\tline two")).status_code == 200
    assert env.store.rows[0].hurdles == "line one\n\tline two"


async def test_bidi_and_zero_width_characters_are_stripped(env):
    res = await env.submit(liked_most="ab\u202ecd\u200bef\u2066gh")
    assert res.status_code == 200
    assert env.store.rows[0].liked_most == "abcdefgh"


# L4: headers everywhere


EXPECTED = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


async def _responses(env, monkeypatch):
    big = await env.http.post("/api/responses", content=b" " * 20_000, headers=JSON)
    bad = await env.http.post("/api/responses", json={"nope": 1, "altcha": await env.solved()})
    monkeypatch.setattr("app.main.Captcha.precheck", lambda *_: 1 / 0)
    boom = await env.submit(altcha_payload="x")
    return {
        "index": await env.http.get("/"),
        "static": await env.http.get("/static/survey.js"),
        "missing": await env.http.get("/nope"),
        "method": await env.http.get("/api/responses"),
        "too_large_413": big,
        "invalid_422": bad,
        "error_500": boom,
        "health": await env.http.get("/healthz"),
    }


async def test_security_headers_on_every_response_kind(env, monkeypatch):
    got = await _responses(env, monkeypatch)
    assert got["static"].status_code == 200
    assert got["missing"].status_code == 404
    assert got["method"].status_code == 405
    assert got["too_large_413"].status_code == 413
    assert got["invalid_422"].status_code == 422
    assert got["error_500"].status_code == 500
    for name, res in got.items():
        for header, value in EXPECTED.items():
            assert res.headers.get(header) == value, (name, header)
        assert "frame-ancestors 'none'" in res.headers["content-security-policy"], name
        assert "camera=()" in res.headers["permissions-policy"], name
        assert res.headers["strict-transport-security"].startswith("max-age="), name


# L6: probe


async def test_healthz_touches_nothing(env):
    res = await env.http.get("/healthz")
    assert res.status_code == 200 and res.json() == {"ok": True}
