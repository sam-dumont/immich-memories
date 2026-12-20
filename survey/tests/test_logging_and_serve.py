"""Round-3 review: log flooding, what a failing start prints, the proxy list, header sizes."""

from __future__ import annotations

import io
import logging
import logging.config
import socket
import sys
import time
import traceback
from urllib.parse import urlsplit

import httpx
import pytest
from app.logconfig import QuietFormatter, log_config
from app.serve import ConfigError, build_config, main

from tests.conftest import NEEDS_DB, TEST_DSN, Env  # noqa: F401
from tests.test_serve import ECHO, free_port, serve, start_process, stop  # noqa: F401


class Written:
    """What the configured handlers wrote, whatever pytest does to sys.stderr."""

    def __init__(self) -> None:
        self.buffer = io.StringIO()

    def readouterr(self):
        text = self.buffer.getvalue()
        self.buffer.seek(0)
        self.buffer.truncate()
        return type("Out", (), {"err": text})


@pytest.fixture
def configured(monkeypatch):
    written = Written()
    monkeypatch.setattr(sys, "stderr", written.buffer)
    logging.config.dictConfig(log_config())
    return written


# M6: a flood of hostile requests must not become a flood of log lines


def test_uvicorn_warnings_are_not_written(configured):
    for _ in range(100):
        logging.getLogger("uvicorn.error").warning("Invalid HTTP request received.")
        logging.getLogger("uvicorn.error").warning("Exceeded concurrency limit.")
        logging.getLogger("uvicorn.error").warning("Unsupported upgrade request.")
    assert configured.readouterr().err == ""


def test_startup_and_shutdown_lines_and_errors_are_still_written(configured):
    error = logging.getLogger("uvicorn.error")
    error.info("Started server process [1]")
    error.info("Application startup complete.")
    error.info("Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)")
    error.info("Shutting down")
    error.error("Something broke")
    err = configured.readouterr().err
    for text in ("Started server process", "startup complete", "running on", "Shutting down"):
        assert text in err
    assert "ERROR uvicorn.error: Something broke" in err


def test_other_uvicorn_info_chatter_is_not_written(configured):
    logging.getLogger("uvicorn.error").info("127.0.0.1:5000 - connection open")
    assert configured.readouterr().err == ""


def test_the_apps_own_logger_still_writes_warnings(configured):
    logging.getLogger("survey").warning("prune slow")
    assert "WARNING survey: prune slow" in configured.readouterr().err


def test_a_websocket_upgrade_and_junk_flood_adds_no_log_lines(serve, capsys):  # noqa: F811
    url = serve({})
    capsys.readouterr()  # the startup lines are fine
    host, port = urlsplit(url).hostname, urlsplit(url).port
    upgrade = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
               "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}  # fmt: skip  # gitleaks:allow
    with httpx.Client() as client:
        for _ in range(500):
            client.get(url, headers=upgrade)
    for _ in range(500):
        with socket.create_connection((host, port)) as sock:
            sock.sendall(b"\x16\x03\x01 not http at all\r\n\r\n")
            sock.settimeout(1)
            try:
                sock.recv(100)
            except OSError:
                pass
    time.sleep(0.2)
    assert capsys.readouterr().err == ""


# L1: what a broken start prints


def test_a_traceback_inside_one_message_is_reduced_to_the_exception_type():
    try:
        raise ValueError('connection to server at "10.1.2.3", port 5432 failed: user "bob"')
    except ValueError:
        text = traceback.format_exc()
    record = logging.LogRecord("uvicorn.error", logging.ERROR, "x", 1, text, None, None)
    line = QuietFormatter("%(levelname)s %(name)s: %(message)s").format(record)
    assert "ValueError" in line
    for leaked in ("10.1.2.3", "5432", "bob", "Traceback", "\n"):
        assert leaked not in line


def test_psycopg_records_show_only_the_exception_type():
    error = RuntimeError('connection to server at "10.1.2.3", port 5432 failed: user "bob"')
    record = logging.LogRecord(
        "psycopg.pool",
        logging.WARNING,
        "x",
        1,
        "error connecting in %r: %s",
        ("pool-1", error),
        None,
    )
    line = QuietFormatter("%(levelname)s %(name)s: %(message)s").format(record)
    assert "RuntimeError" in line
    for leaked in ("10.1.2.3", "5432", "bob", "pool-1"):
        assert leaked not in line


def test_psycopg_loggers_use_the_quiet_formatter(configured):
    pool = logging.getLogger("psycopg.pool")
    pool.warning("error connecting in %r: %s", "pool-1", RuntimeError('host "10.1.2.3"'))
    err = configured.readouterr().err
    assert "WARNING psycopg.pool: database RuntimeError" in err
    assert "10.1.2.3" not in err


@NEEDS_DB
def test_bad_credentials_at_start_print_no_host_user_or_port():
    from psycopg.conninfo import make_conninfo

    bad = make_conninfo(TEST_DSN, user="nobody_here", password="wrong-wrong")  # noqa: S106
    port = free_port()
    proc = start_process(port, bad)
    try:
        proc.wait(timeout=30)
    finally:
        err = stop(proc)
    for leaked in ("127.0.0.1", "55432", "nobody_here", "wrong-wrong", "Traceback", "password"):
        assert leaked not in err, err
    assert "OperationalError" in err


@NEEDS_DB
def test_bad_credentials_on_a_running_pool_print_no_host_user_or_port():
    from psycopg.conninfo import make_conninfo

    bad = make_conninfo(TEST_DSN, user="nobody_here", password="wrong-wrong")  # noqa: S106
    proc = start_process(free_port(), bad, SURVEY_MIGRATE_ON_START="0")
    try:
        proc.wait(timeout=30)
    finally:
        err = stop(proc)
    for leaked in ("127.0.0.1", "55432", "nobody_here", "wrong-wrong", "Traceback", "password"):
        assert leaked not in err, err


# L3: never believe everyone


@pytest.mark.parametrize(
    "value", ["*", " * ", "10.0.0.1,*", "0.0.0.0/0", "::/0", "10.0.0.0/8, 0.0.0.0/0"]
)
def test_a_wildcard_proxy_list_is_refused(value):
    with pytest.raises(ConfigError):
        build_config({"SURVEY_FORWARDED_ALLOW_IPS": value}, app=ECHO)


@pytest.mark.parametrize("value", ["10.0.0.0/8", "10.0.0.1, 192.0.2.7", "2001:db8::/32", ""])
def test_a_real_proxy_list_is_accepted(value):
    build_config({"SURVEY_FORWARDED_ALLOW_IPS": value}, app=ECHO)


def test_the_entry_point_exits_with_a_message_on_a_wildcard(monkeypatch, capsys):
    monkeypatch.setenv("SURVEY_FORWARDED_ALLOW_IPS", "*")
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code not in (0, None)
    assert "SURVEY_FORWARDED_ALLOW_IPS" in str(stopped.value.code) + capsys.readouterr().err


# L2: the header bound is the app's own, because h11's only measures a block that arrives in pieces


async def test_headers_past_16_kb_are_431_with_the_security_headers(env):
    ok = {f"X-Pad-{i}": "a" * 1000 for i in range(8)}  # 8 KB
    assert (await env.http.get("/healthz", headers=ok)).status_code == 200
    big = {f"X-Pad-{i}": "a" * 1000 for i in range(20)}  # 20 KB
    res = await env.http.get("/healthz", headers=big)
    assert res.status_code == 431
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.json() == {"error": "Request headers too large."}


def test_uvicorn_alone_does_not_enforce_it(serve):  # noqa: F811
    """Why the app has its own cap: 100 KB of headers reach the application over a fast link."""
    url = serve({})
    big = {f"X-Pad-{i}": "a" * 1000 for i in range(100)}
    assert httpx.get(url, headers=big).status_code == 200
