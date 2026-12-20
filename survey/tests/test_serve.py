"""The proxy headers are uvicorn's job, restricted to the addresses the operator names."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from app.serve import build_config
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from tests.conftest import NEEDS_DB, TEST_DSN


async def whoami(request: Request) -> PlainTextResponse:
    return PlainTextResponse(request.client.host if request.client else "none")


ECHO = Starlette(routes=[Route("/", whoami)])


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def serve():
    started: list[uvicorn.Server] = []

    def run(env: dict[str, str]) -> str:
        env = {"SURVEY_HOST": "127.0.0.1", "SURVEY_PORT": str(free_port()), **env}
        server = uvicorn.Server(build_config(env, app=ECHO))
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        started.append(server)
        return f"http://127.0.0.1:{env['SURVEY_PORT']}/"

    yield run
    for server in started:
        server.should_exit = True


def test_without_configuration_proxy_headers_are_off():
    assert build_config({}, app=ECHO).proxy_headers is False


def test_a_forwarded_for_from_localhost_is_ignored_by_default(serve):
    url = serve({})
    res = httpx.get(url, headers={"x-forwarded-for": "203.0.113.9"})
    assert res.text == "127.0.0.1"


def test_a_listed_proxy_is_believed_and_an_unlisted_one_is_not(serve):
    trusted = serve({"SURVEY_FORWARDED_ALLOW_IPS": "127.0.0.1"})
    assert httpx.get(trusted, headers={"x-forwarded-for": "203.0.113.9"}).text == "203.0.113.9"
    # The proxy appends the real peer: the leftmost, attacker-written entry never wins.
    spoofed = "198.51.100.66, 203.0.113.9"
    assert httpx.get(trusted, headers={"x-forwarded-for": spoofed}).text == "203.0.113.9"
    other = serve({"SURVEY_FORWARDED_ALLOW_IPS": "10.99.0.1"})
    assert httpx.get(other, headers={"x-forwarded-for": "203.0.113.9"}).text == "127.0.0.1"


def test_access_logs_stay_off():
    assert build_config({}, app=ECHO).access_log is False


# Real processes: what uvicorn writes to stderr, and two cold starts racing each other.

SURVEY_DIR = Path(__file__).resolve().parent.parent
KEY = "75fd3b07d127931f7b5a4b1e415c9526608e69fce6702e1a05f8b3d07b00b766"  # gitleaks:allow


def free_metrics_port() -> int:
    """Each server process gets its own metrics port: the default 9100 would collide."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_process(port: int, dsn: str, **extra: str) -> subprocess.Popen:
    env = {
        **os.environ,
        "SURVEY_HOST": "127.0.0.1",
        "SURVEY_PORT": str(port),
        "SURVEY_METRICS_PORT": str(free_metrics_port()),
        "SURVEY_DATABASE_URL": dsn,
        "SURVEY_ALTCHA_HMAC_KEY": KEY,
        **extra,
    }
    return subprocess.Popen(
        [sys.executable, "-m", "app.serve"],
        cwd=SURVEY_DIR, env=env, stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip


def wait_healthy(port: int, proc: subprocess.Popen) -> None:
    for _ in range(200):
        if proc.poll() is not None:
            raise AssertionError(f"exited early: {proc.stderr.read()[-500:]}")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            time.sleep(0.05)
    raise AssertionError("never became healthy")


def stop(proc: subprocess.Popen) -> str:
    proc.terminate()
    _, err = proc.communicate(timeout=15)
    return err


@NEEDS_DB
def test_hostile_requests_leave_no_traceback_in_the_process_output():
    import base64
    import json

    port = free_port()
    proc = start_process(port, TEST_DSN)
    try:
        wait_healthy(port, proc)
        url = f"http://127.0.0.1:{port}/api/responses"
        huge = {"challenge": {"parameters": {"data": {"t": 1}, "expiresAt": 10**400},
                              "signature": "ab"}}  # fmt: skip
        body = {"source": "app", "interface": "gui", "uses_other_interface": False,
                "uses_scheduler": "no",
                "altcha": base64.b64encode(json.dumps(huge).encode()).decode()}  # fmt: skip
        assert httpx.post(url, json=body).status_code == 400
        with socket.create_connection(("127.0.0.1", port)) as raw:  # hang up mid-body
            raw.sendall(
                b"POST /api/responses HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                b'Content-Length: 500\r\n\r\n{"source": "ap'
            )
            time.sleep(0.2)
        raw = socket.create_connection(("127.0.0.1", port))  # and garbage that is not HTTP
        raw.sendall(b"\x16\x03\x01 not http at all\r\n\r\n")
        raw.close()
        time.sleep(0.3)
        assert httpx.get(f"http://127.0.0.1:{port}/healthz").status_code == 200
    finally:
        err = stop(proc)
    assert "Traceback" not in err and "OverflowError" not in err and "ClientDisconnect" not in err
    assert "127.0.0.1" not in err.replace(f"127.0.0.1:{port}", "")  # no peer address either


@NEEDS_DB
def test_two_cold_starts_on_an_empty_database_both_come_up():
    import psycopg

    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS survey_responses, used_challenges")
    ports = [free_port(), free_port()]
    procs = [start_process(p, TEST_DSN) for p in ports]
    errs = []
    try:
        for port, proc in zip(ports, procs, strict=True):
            wait_healthy(port, proc)
    finally:
        errs = [stop(p) for p in procs]
    assert not any("UniqueViolation" in e for e in errs)


def test_the_concurrency_and_keep_alive_limits_come_from_the_environment():
    config = build_config(
        {"SURVEY_LIMIT_CONCURRENCY": "17", "SURVEY_TIMEOUT_KEEP_ALIVE": "3"}, app=ECHO
    )
    assert (config.limit_concurrency, config.timeout_keep_alive) == (17, 3)
    default = build_config({}, app=ECHO)
    assert default.limit_concurrency == 200 and default.timeout_keep_alive == 5
    assert default.h11_max_incomplete_event_size <= 16 * 1024


def test_the_log_config_never_writes_a_traceback():
    config = build_config({}, app=ECHO)
    assert config.log_config["formatters"]["default"]["()"] == "app.logconfig.QuietFormatter"
