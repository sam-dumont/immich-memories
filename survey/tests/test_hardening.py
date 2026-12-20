"""Round two of the security review: each test is the attack, then what now happens."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import replace

import pytest
from app.logconfig import QuietFormatter
from app.schema import Submission
from pydantic import ValidationError

from tests.conftest import BASE, Env, valid_body

JSON = {"content-type": "application/json"}


def forged_proof(**parameters) -> str:
    """A payload that parses as JSON but carries hostile numbers where the server reads times."""
    blob = {
        "challenge": {
            "parameters": {"data": {"t": 1}, "expiresAt": 2, **parameters},
            "signature": "00" * 32,
        }
    }
    return base64.b64encode(json.dumps(blob).encode()).decode()


# H1: a full limiter table must never turn visitors away


async def test_a_flood_of_rotating_prefixes_does_not_lock_out_a_new_visitor():
    env = Env(replace(BASE, limiter_max_entries=50, challenge_burst=3))
    flood = env.client("2001:db8:0:1::1")
    assert (await flood.get("/api/challenge")).status_code == 200
    for i in range(300):  # one /48 per request, as free tunnels give them
        await env.client(f"2001:db9:{i:x}::1").get("/api/challenge")
    fresh = env.client("203.0.113.40")
    assert (await fresh.get("/api/challenge")).status_code == 200


async def test_one_ipv6_48_rotating_its_64s_is_stopped_on_both_endpoints():
    env = Env(replace(BASE, challenge_burst=2, challenge_per_minute=0.01))
    codes = [
        (await env.client(f"2001:db8:5:{i:x}::1").get("/api/challenge")).status_code
        for i in range(60)
    ]
    assert codes.count(200) <= 2 * 8
    assert 429 in codes
    assert (await env.client("2001:db8:6::1").get("/api/challenge")).status_code == 200


# H2: per-block daily quotas on stored rows


async def test_one_ipv6_48_stores_at_most_its_daily_quota():
    env = Env(replace(BASE, daily_per_block=2, submit_burst=50))
    codes = []
    for i in range(5):
        client = env.client(f"2001:db8:7:{i:x}::1")  # five /64s of one /48
        codes.append((await env.submit(http=client)).status_code)
    assert codes == [200, 200, 429, 429, 429]
    assert len(env.store.rows) == 2
    other = env.client("2001:db8:8::1")
    assert (await env.submit(http=other)).status_code == 200


async def test_one_ipv4_24_stores_at_most_its_daily_quota():
    env = Env(replace(BASE, daily_per_block=1, submit_burst=50))
    codes = [(await env.submit(http=env.client(f"192.0.2.{i}"))).status_code for i in range(1, 4)]
    assert codes == [200, 429, 429]
    assert "resting" in (await env.submit(http=env.client("192.0.2.9"))).json()["error"]


async def test_the_quota_resets_at_utc_midnight():
    env = Env(replace(BASE, daily_per_block=1, submit_burst=50))
    assert (await env.submit()).status_code == 200
    assert (await env.submit()).status_code == 429
    env.clock.now += 86_400
    assert (await env.submit()).status_code == 200


async def test_a_refused_submission_does_not_spend_the_quota():
    env = Env(replace(BASE, daily_per_block=1, submit_burst=50))
    assert (await env.submit(altcha_payload="not-a-proof")).status_code == 400
    assert (await env.submit(website="x")).status_code == 200  # honeypot stores nothing
    assert (await env.submit()).status_code == 200


def test_the_default_quota_is_five_per_block():
    assert BASE.daily_per_block == 5


# M1: the proof's own expiry is what counts, not the stored rounding (store tests cover rows)


# M2: no 500, no traceback, nothing but a type name in the logs


@pytest.mark.parametrize("field", ["expiresAt", "data"])
async def test_an_overflowing_number_in_the_proof_is_a_400_without_a_traceback(env, caplog, field):
    caplog.set_level(logging.DEBUG)
    huge = 10**400
    payload = (
        forged_proof(expiresAt=huge) if field == "expiresAt" else forged_proof(data={"t": huge})
    )
    res = await env.submit(altcha_payload=payload)
    assert res.status_code == 400
    assert "Traceback" not in caplog.text and "OverflowError" not in caplog.text


async def call_asgi(app, receive, path="/api/responses"):
    sent = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "path": path, "raw_path": path.encode(), "query_string": b"", "scheme": "http",
        "server": ("survey.test", 80), "client": ("198.51.100.23", 5000),
        "headers": [(b"host", b"survey.test"), (b"content-type", b"application/json")],
    }  # fmt: skip
    await app(scope, receive, send)
    return sent


async def test_a_client_that_hangs_up_mid_body_leaves_no_traceback(env, caplog):
    caplog.set_level(logging.DEBUG)
    events = iter(
        [
            {"type": "http.request", "body": b'{"source": "ap', "more_body": True},
            {"type": "http.disconnect"},
        ]
    )

    async def receive():
        return next(events)

    await call_asgi(env.app, receive)  # must not raise
    assert not [r for r in caplog.records if r.exc_info]
    assert "ClientDisconnect" not in caplog.text


async def test_nothing_an_inner_layer_raises_escapes_the_outermost_catch_all(env, monkeypatch):
    def boom(*_):
        raise RuntimeError("secret 198.51.100.23")

    monkeypatch.setattr("app.main.Captcha.precheck", boom)
    body = json.dumps({**valid_body(), "altcha": "x"}).encode()
    events = iter([{"type": "http.request", "body": body, "more_body": False}])

    async def receive():
        return next(events, {"type": "http.disconnect"})

    sent = await call_asgi(env.app, receive)  # must not raise
    assert sent[0]["status"] == 500


async def test_a_slow_body_is_cut_off(env):
    slow = Env(replace(BASE, body_timeout_s=0.2))

    async def receive():
        import asyncio

        await asyncio.sleep(5)
        return {"type": "http.request", "body": b"", "more_body": False}

    sent = await call_asgi(slow.app, receive)
    assert sent[0]["status"] == 408


def test_the_log_formatter_prints_the_exception_type_and_nothing_else():
    try:
        raise ValueError("password=hunter2 from 198.51.100.23")
    except ValueError as exc:
        record = logging.LogRecord(
            "uvicorn.error", logging.ERROR, __file__, 1, "Exception in ASGI application",
            None, (type(exc), exc, exc.__traceback__),
        )  # fmt: skip
    line = QuietFormatter("%(levelname)s %(message)s").format(record)
    assert "ValueError" in line
    assert "hunter2" not in line and "198.51.100.23" not in line and "Traceback" not in line
    assert "\n" not in line


# L1: cheap rejections come before any limiter


async def test_cross_site_requests_do_not_burn_the_visitors_bucket():
    env = Env(replace(BASE, challenge_burst=2, challenge_per_minute=0.01, submit_burst=1))
    for _ in range(10):
        res = await env.http.get("/api/challenge", headers={"sec-fetch-site": "cross-site"})
        assert res.status_code == 403
    assert (await env.http.get("/api/challenge")).status_code == 200
    for _ in range(5):
        res = await env.http.post(
            "/api/responses", json={}, headers={"origin": "https://x.example"}
        )
        assert res.status_code == 403
        res = await env.http.post(
            "/api/responses", content=b"x", headers={"content-type": "text/plain"}
        )
        assert res.status_code == 415
    assert (await env.submit()).status_code == 200  # the one submit token is still there


# L2: every control character


@pytest.mark.parametrize("bad", ["a\x80b", "a\x85b", "a\x9bb", "a\x9fb", "a\x7fb"])
async def test_c1_controls_and_del_are_422(env, bad):
    body = {**valid_body(), "liked_most": bad, "altcha": await env.solved()}
    res = await env.http.post("/api/responses", content=json.dumps(body), headers=JSON)
    assert res.status_code == 422


def test_ordinary_text_with_newlines_tabs_and_accents_still_validates():
    sub = Submission.model_validate(
        {**valid_body(), "hurdles": "caf\u00e9\n\tna\u00efve \U0001f600"}
    )
    assert sub.hurdles.startswith("caf")
    with pytest.raises(ValidationError):
        Submission.model_validate({**valid_body(), "hurdles": "a\u009bb"})


# L6: the spent-challenge table is bounded by what the limiters let through


async def test_a_submit_flood_from_one_ipv6_48_stores_a_bounded_number_of_spent_challenges():
    env = Env(replace(BASE, submit_burst=3, submit_per_minute=0.01, challenge_burst=500))
    solved = [await env.solved() for _ in range(40)]
    for i in range(400):
        client = env.client(f"2001:db8:9:{i:x}::1")
        payload = solved[i] if i < len(solved) else "junk"
        await env.submit(altcha_payload=payload, http=client, wait=0.0)
    # at most the /48 attempt bucket (burst 3 x 8 x 8) can spend a challenge, however many /64s
    assert len(env.store.used) <= 3 * 8 * 8


async def test_spent_challenges_are_pruned_on_a_timer_not_only_every_fiftieth_use():
    import asyncio

    env = Env(replace(BASE, prune_interval_s=0.05))
    async with env.app.router.lifespan_context(env.app):
        await asyncio.sleep(0.4)
    assert env.store.pruned >= 3
    settled = env.store.pruned
    await asyncio.sleep(0.2)
    assert env.store.pruned == settled  # the timer stops with the app


def test_the_default_prune_interval_is_five_minutes():
    assert BASE.prune_interval_s == 300.0


# L7: text that only disguises other text is removed


@pytest.mark.parametrize(
    "hidden",
    [
        "\ufe00", "\ufe0f", "\U000e0100", "\U000e01ef",  # variation selectors
        "\u115f", "\u1160", "\u3164", "\uffa0",  # hangul fillers
        "\u034f", "\u17b4", "\u17b5", "\u180b", "\u180c", "\u180d", "\u180f",
        "\u2065", "\U000e0001", "\U000e0020", "\U000e007f",  # tags
        "\u200b", "\u202e", "\u2060",  # format characters, as before
    ],
)  # fmt: skip
def test_invisible_characters_are_stripped_from_free_text(hidden):
    sub = Submission.model_validate({**valid_body(), "liked_most": f"a{hidden}b{hidden}"})
    assert sub.liked_most == "ab"


def test_a_line_separator_becomes_a_newline_and_ordinary_text_is_untouched():
    sub = Submission.model_validate({**valid_body(), "other": "one\u2028two\u2029three café 日本"})
    assert sub.other == "one\ntwo\nthree café 日本"
