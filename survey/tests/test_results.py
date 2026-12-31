"""The private results page: a process of its own that only reads, and only behind a login."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest
from app.config import ConfigError
from app.migrate import apply as apply_migrations
from app.results import Results, create_app, read_page
from psycopg.conninfo import make_conninfo

from .conftest import NEEDS_DB, TEST_DSN

SURVEY = Path(__file__).resolve().parent.parent
LOGGED_IN = {"X-Forwarded-User": "someone"}
ROLE, PASSWORD = "survey_results_test", "results-test-only"  # noqa: S105 - throwaway role


def client(read=lambda: "<p>page</p>", **over) -> httpx.AsyncClient:
    settings = Results(**{"database_url": "postgresql://unused", **over})
    transport = httpx.ASGITransport(app=create_app(settings, read), raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://results.test")


async def test_the_page_is_built_again_at_every_visit():
    visits = iter(["<p>one</p>", "<p>two</p>"])
    http = client(lambda: next(visits))
    assert (await http.get("/", headers=LOGGED_IN)).text == "<p>one</p>"
    assert (await http.get("/", headers=LOGGED_IN)).text == "<p>two</p>"


@pytest.mark.parametrize("headers", [{}, {"X-Forwarded-User": ""}, {"X-Forwarded-User": "  "}])
async def test_a_request_the_login_proxy_did_not_vouch_for_never_reads_an_answer(headers):
    def read() -> str:
        raise AssertionError("the database was read")

    response = await client(read).get("/", headers=headers)
    assert response.status_code == 403
    assert "page" not in response.text


async def test_the_page_is_never_cached_and_runs_no_script():
    response = await client().get("/", headers=LOGGED_IN)
    assert response.headers["cache-control"] == "no-store"
    csp = response.headers["content-security-policy"]
    assert csp.startswith("default-src 'none'; style-src 'unsafe-inline'")
    assert "script-src" not in csp and "frame-ancestors 'none'" in csp
    for name in ("x-content-type-options", "x-frame-options", "referrer-policy",
                 "strict-transport-security", "permissions-policy"):  # fmt: skip
        assert name in response.headers, name


async def test_a_failed_read_says_so_and_logs_the_type_only(caplog):
    def read() -> str:
        raise psycopg.OperationalError("host db.internal user secret: an answer")

    response = await client(read).get("/", headers=LOGGED_IN)
    assert response.status_code == 503
    assert "OperationalError" in caplog.text
    for leak in ("db.internal", "secret", "an answer"):
        assert leak not in response.text and leak not in caplog.text


async def test_health_needs_no_login_and_nothing_else_is_served():
    http = client()
    assert (await http.get("/healthz")).text == "ok"
    for path in ("/api/responses", "/api/challenge", "/metrics", "/static/survey.js", "/docs"):
        assert (await http.get(path, headers=LOGGED_IN)).status_code == 404, path
    assert (await http.post("/", headers=LOGGED_IN)).status_code == 405


def test_the_public_form_never_loads_the_results_page():
    code = "import sys, app.main, app.serve; print('app.results' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], cwd=SURVEY, capture_output=True, text=True)
    assert done.stdout.strip() == "False", done.stderr


def test_it_refuses_to_start_without_a_database_or_open_to_a_network_without_a_login():
    dsn = {"SURVEY_RESULTS_DATABASE_URL": "postgresql://x"}
    with pytest.raises(ConfigError, match="SURVEY_RESULTS_DATABASE_URL"):
        Results.from_env({"SURVEY_DATABASE_URL": "postgresql://the-forms-own"})
    with pytest.raises(ConfigError, match="SURVEY_RESULTS_LOGIN_HEADER"):
        Results.from_env({**dsn, "SURVEY_RESULTS_LOGIN_HEADER": "", "SURVEY_HOST": "192.0.2.1"})
    assert Results.from_env({**dsn, "SURVEY_RESULTS_LOGIN_HEADER": ""}).login_header == ""
    assert Results.from_env(dsn).login_header == "X-Forwarded-User"


async def test_without_a_login_header_the_local_page_opens():
    assert (await client(login_header="").get("/")).status_code == 200


# The database role


@pytest.fixture
def results_dsn():
    def drop(conn) -> None:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
            conn.execute(f"DROP OWNED BY {ROLE}")
            conn.execute(f"DROP ROLE {ROLE}")

    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        drop(conn)
        conn.execute("DROP TABLE IF EXISTS survey_responses, used_challenges")
        conn.execute(f"CREATE ROLE {ROLE} LOGIN PASSWORD '{PASSWORD}'")
    yield make_conninfo(TEST_DSN, user=ROLE, password=PASSWORD)
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        drop(conn)


@NEEDS_DB
async def test_the_results_role_reads_the_answers_and_can_do_nothing_else(results_dsn):
    await apply_migrations(TEST_DSN, results_role=ROLE)
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO survey_responses (day, source, interface, uses_other_interface,"
            " uses_scheduler, features, liked_most, missed_most, hurdles, other) VALUES"
            " ('2026-01-02', 'app', 'gui', false, 'no', '{period}', '=1+1 <b>', '', '', '')"
        )
    page = read_page(Results(results_dsn))
    assert "1 response" in page and "=1+1 &lt;b&gt;" in page and "Period films" in page

    forbidden = [
        "INSERT INTO survey_responses (day) VALUES (now())",
        "UPDATE survey_responses SET source = 'x'",
        "DELETE FROM survey_responses",
        "TRUNCATE survey_responses",
        "SELECT xmin FROM survey_responses",  # would tell the order answers arrived in
        "SELECT sig_hash FROM used_challenges",
        "SELECT expires_on FROM used_challenges",
        "SELECT prune_used_challenges()",
        "CREATE TEMPORARY TABLE intruder (x int)",
    ]
    with psycopg.connect(results_dsn, autocommit=True) as conn:
        for statement in forbidden:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


@NEEDS_DB
async def test_the_page_reads_in_a_read_only_session(results_dsn):
    """Whatever role the DSN names, the owner included, the page cannot write."""
    from app.results import connect

    await apply_migrations(TEST_DSN, results_role=ROLE)
    with connect(TEST_DSN) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM survey_responses")
