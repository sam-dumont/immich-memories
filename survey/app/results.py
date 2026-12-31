"""The operator's private results page: `python -m app.results`.

One page, read-only: at each visit it reads the answers and returns the report that
scripts/report.py builds. It is a process of its own, never a route of the public form: the form's
process does not import this module, and its database role cannot read an answer.

It has no login. A login proxy in front must admit the operator only, and set a header naming who
logged in (SURVEY_RESULTS_LOGIN_HEADER) that it never passes on from a client. Without that header
the page answers 403 before it touches the database, so a route that loses its login shows nothing.
Nothing is stored or cached, and no answer is ever logged.
"""

from __future__ import annotations

import io
import ipaddress
import logging
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import psycopg
import uvicorn
from scripts.export_csv import QUERY, write_rows
from scripts.report import parse_rows, render
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Route

from app.config import ConfigError, Settings, whole_number
from app.headers import HeaderCap, SecurityHeaders
from app.serve import build_config

log = logging.getLogger("survey")

# Tighter than the form's: this page has no script, no image and no request of its own.
PAGE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


@dataclass(frozen=True)
class Results:
    database_url: str
    login_header: str = "X-Forwarded-User"
    daily_cap: int = Settings.daily_cap

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Results:
        # A name of its own, so the form's DSN is never picked up here by accident, nor this one there.
        dsn = env.get("SURVEY_RESULTS_DATABASE_URL", "")
        if not dsn:
            raise ConfigError(
                "SURVEY_RESULTS_DATABASE_URL is not set: give it a postgresql:// address"
            )
        header = env.get("SURVEY_RESULTS_LOGIN_HEADER", cls.login_header).strip()
        if not header and not _loopback(env.get("SURVEY_HOST", "127.0.0.1")):
            raise ConfigError(
                "SURVEY_RESULTS_LOGIN_HEADER may be empty only when SURVEY_HOST is this machine"
            )
        cap = whole_number(env, "SURVEY_DAILY_CAP", cls.daily_cap, low=1, high=10_000_000)
        return cls(dsn, header, cap)


def connect(dsn: str) -> psycopg.Connection:
    """A session that cannot write and gives up after 10 seconds, whatever the role may do."""
    options = "-c default_transaction_read_only=on -c statement_timeout=10000"
    return psycopg.connect(dsn, connect_timeout=5, options=options)


def read_page(settings: Results) -> str:
    """The rows through the export and into the report: the same path as the two commands."""
    exported = io.StringIO(newline="")
    with connect(settings.database_url) as conn:
        write_rows(exported, conn.execute(QUERY))
    exported.seek(0)
    return render(parse_rows(exported), daily_cap=settings.daily_cap)


def create_app(settings: Results, read: Callable[[], str] | None = None) -> Starlette:
    build = read or (lambda: read_page(settings))

    def page(request: Request) -> Response:
        header = settings.login_header
        if header and not request.headers.get(header, "").strip():
            return PlainTextResponse("Log in first.", status_code=403)
        try:
            html = build()
        except Exception as exc:  # the type only: a message can carry the DSN or an answer
            log.error("results page failed: %s", type(exc).__name__)
            return PlainTextResponse("The answers can't be read right now.", status_code=503)
        return HTMLResponse(html, headers={"Content-Security-Policy": PAGE_CSP})

    def health(request: Request) -> Response:
        return PlainTextResponse("ok")

    return Starlette(
        routes=[Route("/", page), Route("/healthz", health)],
        middleware=[Middleware(SecurityHeaders), Middleware(HeaderCap)],
    )


def main() -> None:
    try:
        config = build_config(os.environ, create_app(Results.from_env(os.environ)))
    except ConfigError as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(2) from None
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
