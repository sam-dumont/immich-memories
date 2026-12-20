"""Round-4 review: the pre-body block charge, a well-formed 431, the day an insert counted,
startup errors that never echo a value, in-memory retention on a timer, combining-mark spam."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
import unicodedata
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest
from app import main as survey_main
from app.config import Settings
from app.headers import HeaderCap
from app.quota import DailyQuota
from app.ratelimit import RateLimiter
from app.schema import Submission
from app.store import Insert

from tests.conftest import (
    BASE,
    KEY_FOR_PROCESSES,
    NEEDS_DB,
    TEST_DSN,
    Env,
    MemoryStore,
    valid_body,
)

SURVEY_DIR = Path(__file__).resolve().parent.parent


def junk_body() -> dict:
    return {**valid_body(), "altcha": "A" * 200}


# M1: a flood of junk is limited per block before any parsing, and junk never reaches validation


async def test_rotating_64s_in_one_48_are_limited_before_the_body_is_processed():
    env = Env(replace(BASE, submit_burst=5, submit_per_minute=2.0))
    codes = []
    for i in range(400):  # 400 /64s of one /48, one junk post each
        res = await env.client(f"2001:db8:48:{i:x}::1").post("/api/responses", json=junk_body())
        codes.append(res.status_code)
    assert codes.count(429) >= 60  # the /48 and /56 attempt buckets (320 and 160) ran dry
    assert codes.count(400) <= 340


async def test_a_junk_post_is_refused_before_validation_or_text_cleaning(monkeypatch):
    env = Env(BASE)
    calls = []
    real = survey_main.Submission.model_validate
    monkeypatch.setattr(
        survey_main.Submission, "model_validate", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    res = await env.http.post("/api/responses", json=junk_body())
    assert res.status_code == 400 and calls == []
    # An invalid schema with a bad proof is the anti-bot refusal too: the proof comes first.
    res = await env.http.post("/api/responses", json={"altcha": "A" * 50, "bogus": 1})
    assert res.status_code == 400 and calls == []


async def test_a_good_proof_with_an_invalid_body_is_still_422(env):
    proof = await env.solved()
    res = await env.http.post("/api/responses", json={"altcha": proof, "bogus": 1})
    assert res.status_code == 422


async def test_a_neighbour_in_the_same_24_gets_through_after_a_modest_junk_flood():
    env = Env(replace(BASE, submit_burst=5, submit_per_minute=2.0))
    for i in range(1, 41):  # 40 addresses of the /24, five junk posts each: 200 attempts
        peer = env.client(f"192.0.2.{i}")
        for _ in range(5):
            await peer.post("/api/responses", json=junk_body())
    assert (await env.submit(http=env.client("192.0.2.200"))).status_code == 200


async def test_the_attempt_buckets_are_bigger_than_the_valid_challenge_buckets():
    limiter = RateLimiter(5, 0.01, clock=lambda: 0.0)
    attempts = sum(limiter.allow_attempt(f"192.0.2.{i % 250 + 1}") for i in range(2000))
    valid = sum(limiter.allow_blocks("192.0.2.1") for _ in range(2000))
    assert valid == 5 * 8  # the /24 valid-challenge bucket
    assert attempts > 4 * valid  # the pre-body one is far more generous


# M2: the 431 is a well-formed response, whatever else the app builds by hand


async def collect(app, scope) -> list[dict]:
    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    async def receive() -> dict:
        return {"type": "http.request"}

    await app(scope, receive, send)
    return sent


async def test_the_431_declares_the_length_of_its_own_body():
    async def inner(*_):
        raise AssertionError("not reached")

    big = [(b"x-pad", b"a" * 20_000)]
    scope = {"type": "http", "headers": big, "path": "/"}
    start, body = await collect(HeaderCap(inner), scope)
    declared = dict(start["headers"])[b"content-length"]
    assert int(declared) == len(body["body"])


def raw_exchange(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(request)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
        return b"".join(chunks)


def free_metrics_port() -> int:
    """Each server process gets its own metrics port: the default 9100 would collide."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_server(port: int, dsn: str, **extra: str) -> subprocess.Popen:
    env = {
        **os.environ,
        "SURVEY_HOST": "127.0.0.1",
        "SURVEY_PORT": str(port),
        "SURVEY_METRICS_PORT": str(free_metrics_port()),
        "SURVEY_DATABASE_URL": dsn,
        "SURVEY_ALTCHA_HMAC_KEY": KEY_FOR_PROCESSES,
        **extra,
    }
    return subprocess.Popen(
        [sys.executable, "-m", "app.serve"],
        cwd=SURVEY_DIR, env=env, stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_healthy(port: int, proc: subprocess.Popen) -> None:
    for _ in range(200):
        assert proc.poll() is None, proc.stderr.read()[-500:]
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            time.sleep(0.05)
    raise AssertionError("never became healthy")


@NEEDS_DB
def test_a_431_over_a_real_socket_is_well_formed_and_logs_nothing():
    port = free_port()
    proc = start_server(port, TEST_DSN)
    try:
        wait_healthy(port, proc)
        pad = b"X-Pad: " + b"a" * 1000 + b"\r\n"
        head = b"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n" + pad * 20 + b"\r\n"
        answer = raw_exchange(port, head)
        raw_head, _, body = answer.partition(b"\r\n\r\n")
        lines = raw_head.split(b"\r\n")
        assert lines[0].startswith(b"HTTP/1.1 431")
        declared = next(line for line in lines if line.lower().startswith(b"content-length"))
        assert int(declared.split(b":")[1]) == len(body)
        assert httpx.get(f"http://127.0.0.1:{port}/healthz").status_code == 200
    finally:
        proc.terminate()
        _, err = proc.communicate(timeout=15)
    assert "ERROR" not in err and "Exception" not in err and "Traceback" not in err


# L4: the flag marks the day the insert counted, not the day the answer arrived


class MidnightStore(MemoryStore):
    """The first insert waits on the database past midnight, then reports the day it counted."""

    def __init__(self) -> None:
        super().__init__()
        self.crossed = False

    async def insert(self, sub: Submission, daily_cap: int) -> Insert:
        if not self.crossed:
            self.crossed = True
            counted = int(self.clock.now // 86_400)
            self.clock.now += 86_400  # the pool wait carried the request into the next day
            return Insert(day=counted, stored=False)
        return await super().insert(sub, daily_cap)


async def test_a_day_that_filled_before_midnight_does_not_close_the_next_one():
    env = Env(replace(BASE, daily_per_block=50), MidnightStore())
    assert (await env.submit()).status_code == 429  # yesterday was full
    assert (await env.submit()).status_code == 200  # the new day is open


# L5: a startup error names the variable, never its value, and prints no traceback

SECRET = "SECRETish"  # noqa: S105 - a marker that must never appear in output


def run_serve(**env: str) -> subprocess.CompletedProcess:
    full = {
        **{k: v for k, v in os.environ.items() if not k.startswith("SURVEY_")},
        "SURVEY_DATABASE_URL": "postgresql://u:p@127.0.0.1:1/none",
        "SURVEY_ALTCHA_HMAC_KEY": KEY_FOR_PROCESSES,
        **env,
    }
    return subprocess.run(  # noqa: S603 - our own module, a fixed command
        [sys.executable, "-m", "app.serve"],
        cwd=SURVEY_DIR, env=full, capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip


@pytest.mark.parametrize(
    "variable",
    [
        "SURVEY_DAILY_CAP",
        "SURVEY_PORT",
        "SURVEY_DAILY_PER_BLOCK",
        "SURVEY_DAILY_PER_V6_32",
        "SURVEY_POW_SLOTS",
        "SURVEY_LIMIT_CONCURRENCY",
        "SURVEY_TIMEOUT_KEEP_ALIVE",
    ],
)
def test_a_bad_number_prints_one_line_naming_only_the_variable(variable):
    done = run_serve(**{variable: SECRET})
    assert done.returncode == 2
    assert SECRET not in done.stderr and "Traceback" not in done.stderr
    assert variable in done.stderr and len(done.stderr.strip().splitlines()) == 1


def test_a_weak_hmac_key_prints_one_line_without_the_key():
    weak = "weakkey" + SECRET
    done = run_serve(SURVEY_ALTCHA_HMAC_KEY=weak)
    assert done.returncode == 2
    assert weak not in done.stderr and SECRET not in done.stderr
    assert "Traceback" not in done.stderr
    assert "SURVEY_ALTCHA_HMAC_KEY" in done.stderr and len(done.stderr.strip().splitlines()) == 1


def test_a_missing_database_url_is_one_line_too():
    done = run_serve(SURVEY_DATABASE_URL="")
    assert done.returncode == 2 and "SURVEY_DATABASE_URL" in done.stderr
    assert "Traceback" not in done.stderr


def test_the_migration_job_never_echoes_the_dsn():
    dsn = f"postgresql://user:{SECRET}@127.0.0.1:1/none"
    done = subprocess.run(  # noqa: S603 - our own module, a fixed command
        [sys.executable, "-m", "app.migrate"],
        cwd=SURVEY_DIR, capture_output=True, text=True, timeout=30, check=False,
        env={**os.environ, "SURVEY_MIGRATE_DATABASE_URL": dsn},
    )  # fmt: skip
    assert done.returncode == 1
    assert SECRET not in done.stderr and "Traceback" not in done.stderr


def test_a_bad_number_in_the_environment_is_a_config_error_not_a_value_error(monkeypatch):
    from app.config import ConfigError

    monkeypatch.setenv("SURVEY_DAILY_CAP", SECRET)
    with pytest.raises(ConfigError) as raised:
        Settings.from_env()
    assert SECRET not in str(raised.value) and "SURVEY_DAILY_CAP" in str(raised.value)


# L6: what is kept in memory is cleared on the timer, with no traffic


def test_idle_limiter_entries_are_swept_without_a_request():
    now = [0.0]
    limiter = RateLimiter(5, 2.0, clock=lambda: now[0])
    limiter.allow("192.0.2.1")
    limiter.allow_attempt("192.0.2.1")
    assert limiter.entries() > 0
    now[0] += 700
    limiter.sweep()
    assert limiter.entries() == 0


def test_yesterdays_quota_counts_are_dropped_without_a_request():
    now = [86_400.0 * 10 + 100]
    quota = DailyQuota(5, lambda: now[0])
    assert quota.reserve("192.0.2.1") and quota.entries() > 0
    now[0] += 86_400
    quota.sweep()
    assert quota.entries() == 0


async def test_the_prune_timer_sweeps_the_limiters_and_the_quota():
    env = Env(replace(BASE, prune_interval_s=0.02, submit_burst=5, daily_per_block=50))
    assert (await env.submit()).status_code == 200
    limiters = env.app.state.memory
    assert sum(part.entries() for part in limiters) > 0
    async with env.app.router.lifespan_context(env.app):
        env.clock.now += 86_400  # a day passes with nobody visiting
        # The limiters read a monotonic clock of their own, so only the quota moves here.
        await asyncio.sleep(0.2)
    assert limiters[-1].entries() == 0  # the quota


# Zalgo: combining marks are capped per base character


def test_a_stack_of_combining_marks_is_capped_at_four_per_character():
    stacked = "e" + "\u0301" * 500 + "x" + "\u0323" * 3
    cleaned = Submission.model_validate({**valid_body(), "liked_most": stacked}).liked_most
    assert cleaned == "e" + "\u0301" * 4 + "x" + "\u0323" * 3
    assert sum(unicodedata.category(c).startswith("M") for c in cleaned) == 7


def test_accents_and_scripts_that_need_marks_pass_untouched():
    words = "Éléphant déjà vu, नमस्ते, Việt Nam, 한국어"
    assert Submission.model_validate({**valid_body(), "liked_most": words}).liked_most == words


def test_marks_at_the_start_of_the_text_are_capped_too():
    stacked = "\u0301" * 50 + "a"
    assert Submission.model_validate({**valid_body(), "liked_most": stacked}).liked_most == (
        "\u0301" * 4 + "a"
    )


@NEEDS_DB
async def test_the_postgres_insert_reports_and_stores_the_day_of_its_own_clock():
    import psycopg
    from app.store import PostgresStore

    moment = 86_400.0 * 20_000 + 5  # 20,000 days after the epoch
    store = PostgresStore(TEST_DSN, clock=lambda: moment)
    await store.init()
    try:
        with psycopg.connect(TEST_DSN, autocommit=True) as conn:
            conn.execute("TRUNCATE survey_responses")
        sub = Submission.model_validate({**valid_body(), "altcha": "x"})
        assert await store.insert(sub, 5) == Insert(day=20_000, stored=True)
        with psycopg.connect(TEST_DSN, autocommit=True) as conn:
            (day,) = conn.execute("SELECT day FROM survey_responses").fetchone()
        assert (day - date(1970, 1, 1)).days == 20_000
        assert await store.insert(sub, 1) == Insert(day=20_000, stored=False)
    finally:
        await store.close()
