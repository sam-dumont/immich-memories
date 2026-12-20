"""The survey service: one page, a challenge endpoint and one submit endpoint.

Privacy contract: no request data is logged, the client address feeds only the
in-memory rate limiter, nothing sets a cookie.

Cheap checks run before expensive ones: cross-site, content type, the client's own rate limit,
the wider blocks' generous "attempt" limit, size, JSON, challenge signature and expiry (read from
the parsed JSON before any schema validation or text cleaning), day already full, block quota,
single use (the challenge is spent here, so a bad body burns it too), schema, proof of work, the
wider blocks' valid-challenge rate limit (only a proof that checked out is charged), daily cap,
insert.
Nothing that costs the server nothing (a cross-site or wrong-type request) touches a limiter, so
it cannot be used to drain a visitor's bucket.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp

from app.captcha import Busy, Captcha, Challenge
from app.catchall import CatchAll
from app.config import Settings
from app.features import FEATURES
from app.headers import HEADERS, HeaderCap, SecurityHeaders
from app.metrics import Metrics, Reason, Scope
from app.metrics_server import start_metrics_server
from app.quota import DailyQuota
from app.ratelimit import RateLimiter
from app.schema import Submission
from app.setup_fields import SETUP_FIELDS
from app.store import PostgresStore, Store

log = logging.getLogger("survey")

STATIC = Path(__file__).resolve().parent.parent / "static"
RESTING = {"error": "The survey is resting, please try again later."}
ANTI_BOT = "The anti-bot check failed, please try again."


def client_address(request: Request) -> str:
    """Read only to key the rate limiter; never stored or logged.

    This is the TCP peer. Behind a proxy, uvicorn (see app/serve.py) replaces it with the address
    the proxy reported, and only for proxies the operator listed. The X-Forwarded-For header is
    never read here: a client can write any leftmost value it likes.
    """
    return request.client.host if request.client else "unknown"


def cross_site(request: Request) -> bool:
    """A browser telling us the request was not made by our own page.

    Browsers always send Sec-Fetch-Site and Origin on fetches; a script that leaves them out is
    not a browser and gains nothing here, since it could write any request anyway. This stops a
    third-party page from making a visitor's browser submit or burn challenges.
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin":
        return True
    origin = request.headers.get("origin")
    if origin is None:
        return False
    return urlsplit(origin).netloc != request.headers.get("host", "")


def render_page() -> str:
    boxes = "\n".join(
        f'<label class="check"><input type="checkbox" name="features" value="{slug}"> '
        f"{html.escape(label)}</label>"
        for slug, label in FEATURES.items()
    )
    pickers = "\n".join(
        f'<fieldset class="setup-pick"><legend>{html.escape(question)}</legend>'
        + "".join(
            f'<label class="check"><input type="radio" name="setup-{name}" value="{slug}"'
            f"{' checked' if slug == 'unknown' else ''}> {html.escape(label)}</label>"
            for slug, label in options.items()
        )
        + "</fieldset>"
        for name, (question, options) in SETUP_FIELDS.items()
    )
    return (
        (STATIC / "index.html")
        .read_text()
        .replace("<!--FEATURES-->", boxes)
        .replace("<!--SETUP-->", pickers)
    )


async def read_capped(request: Request, limit: int, timeout_s: float) -> bytes | None:
    """The body, or None once it passes the cap. Checked before any parsing.

    Raises TimeoutError when the body takes longer than `timeout_s` to arrive, and Starlette's
    ClientDisconnect when the client hangs up mid-body; the caller answers both.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    body = b""
    async with asyncio.timeout(timeout_s):
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                return None
    return body


def cheap_refusal(request: Request, needs_json: bool, metrics: Metrics) -> JSONResponse | None:
    """Refusals that cost nothing, made before any limiter so they can't spend anyone's bucket."""
    if cross_site(request):
        metrics.refuse(Reason.BAD_ORIGIN)
        return JSONResponse(
            {"error": "Cross-site requests are refused."}, status_code=403, headers=HEADERS
        )
    if needs_json and request.headers.get("content-type", "").split(";")[0].strip().lower() != (
        "application/json"
    ):
        metrics.refuse(Reason.BAD_CONTENT_TYPE)
        return JSONResponse({"error": "Send application/json."}, status_code=415, headers=HEADERS)
    return None


class Swept(Protocol):
    """What the prune timer needs of an in-memory table: forget what is past its retention."""

    def sweep(self) -> None: ...

    def entries(self) -> int: ...


class SurveyApp(FastAPI):
    metrics: Metrics

    def build_middleware_stack(self) -> ASGIApp:
        return CatchAll(super().build_middleware_stack(), self.metrics)


def create_app(
    settings: Settings,
    store: Store | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    captcha = Captcha(
        settings.altcha_hmac_key,
        settings.altcha_cost,
        settings.challenge_ttl_s,
        clock,
        settings.pow_slots,
        settings.pow_wait_s,
        settings.altcha_key_prefix,
    )
    submit_limit = RateLimiter(
        settings.submit_burst,
        settings.submit_per_minute,
        max_entries=settings.limiter_max_entries,
        v6_32_scale=settings.limiter_v6_32_scale,
    )
    challenge_limit = RateLimiter(
        settings.challenge_burst,
        settings.challenge_per_minute,
        max_entries=settings.limiter_max_entries,
        v6_32_scale=settings.limiter_v6_32_scale,
    )
    quota = DailyQuota(settings.daily_per_block, clock, settings.daily_per_v6_32)
    # The UTC day the database last said was full; the app then spends nothing more on that day.
    full_day: int | None = None
    db = store or PostgresStore(
        settings.database_url,
        migrate=settings.migrate_on_start,
        migrate_dsn=settings.migrate_database_url,
    )
    page = render_page()
    metrics = Metrics()

    def refuse(reason: Reason, scope: Scope | None = None) -> None:
        metrics.refuse(reason, scope)

    memory: list[Swept] = [submit_limit, challenge_limit, quota]

    async def prune_forever() -> None:
        while True:
            await asyncio.sleep(settings.prune_interval_s)
            for part in memory:  # what the page says is forgotten, forgotten with no traffic too
                part.sweep()
            try:
                await db.prune_used()
            except Exception as exc:  # a failed prune is retried at the next tick
                log.error("prune failed %s", type(exc).__name__)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await db.init()  # prunes once at start
        pruner = asyncio.create_task(prune_forever())
        # On its own port, never the public one; 0 (tests, embedding) starts none.
        exporter = (
            await start_metrics_server(metrics, settings.host, settings.metrics_port)
            if settings.metrics_port
            else None
        )
        try:
            yield
        finally:
            if exporter:
                exporter.close()
            pruner.cancel()
            await db.close()

    app = SurveyApp(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.metrics = metrics
    app.state.memory = memory
    app.add_middleware(HeaderCap, metrics=metrics)
    app.add_middleware(SecurityHeaders)  # outermost: the 431 gets the security headers too

    def reply(content: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(content, status_code=status, headers=HEADERS)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled %s", type(exc).__name__)  # the type only: never request data
        refuse(Reason.INTERNAL_ERROR)
        return reply({"error": "Something went wrong."}, 500)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        return reply({"ok": True})

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/api/challenge")
    async def challenge(request: Request) -> JSONResponse:
        if (refused := cheap_refusal(request, False, metrics)) is not None:
            return refused
        client = client_address(request)
        if not challenge_limit.allow_client(client):
            refuse(Reason.RATE_LIMITED, Scope.CLIENT)
            return reply(RESTING, 429)
        if not challenge_limit.allow_blocks(client):
            refuse(Reason.RATE_LIMITED, Scope.BLOCK)
            return reply(RESTING, 429)
        metrics.challenge_issued()
        return reply(captcha.challenge())

    @app.post("/api/responses")
    async def responses(request: Request) -> JSONResponse:
        if (refused := cheap_refusal(request, True, metrics)) is not None:
            return refused
        client = client_address(request)
        # The client's own bucket first, then the wide attempt buckets of its blocks: both before
        # the body is read. The valid-challenge buckets are charged only for a proof that checked out
        # (a signed challenge is free to get): junk must not lock out the network it sits in.
        if not submit_limit.allow_client(client):
            refuse(Reason.RATE_LIMITED, Scope.CLIENT)
            return reply(RESTING, 429)
        if not submit_limit.allow_attempt(client):
            refuse(Reason.RATE_LIMITED, Scope.ATTEMPT_BLOCK)
            return reply(RESTING, 429)
        try:
            body = await read_capped(request, settings.max_body_bytes, settings.body_timeout_s)
        except ClientDisconnect:
            refuse(Reason.CUT_OFF)
            return reply({"error": "The request was cut off."}, 400)  # nobody is listening
        except TimeoutError:
            refuse(Reason.SLOW_BODY)
            return reply({"error": "Too slow."}, 408)
        if body is None:
            refuse(Reason.TOO_LARGE)
            return reply({"error": "Too large."}, 413)
        try:
            parsed = json.loads(body)  # parsed once; the schema reads this same object
        except (ValueError, RecursionError):
            parsed = None
        if not isinstance(parsed, dict):
            refuse(Reason.BAD_JSON)
            return reply({"error": "Invalid submission."}, 422)
        # The signature and expiry first: a body that does not carry a challenge we signed never
        # reaches schema validation or text cleaning, the dearest part of reading it.
        payload = parsed.get("altcha")
        challenge = captcha.precheck(payload) if isinstance(payload, str) else None
        if challenge is None:
            refuse(Reason.BAD_CHALLENGE)
            return reply({"error": ANTI_BOT}, 400)
        return await accept(parsed, challenge, client)

    def utc_day() -> int:
        return int(clock() // 86_400)

    async def accept(parsed: dict, challenge: Challenge, client: str) -> JSONResponse:
        nonlocal full_day
        if full_day == utc_day():  # the database already said so: spend nothing on today's rest
            refuse(Reason.DAILY_CAP)
            return reply(RESTING, 429)
        if not quota.has_room(client):  # this network block has had its share of today's rows
            refuse(Reason.BLOCK_QUOTA)
            return reply(RESTING, 429)
        try:
            # Spent first, before the body is validated and whether or not the proof is right: a
            # signature buys one look at a body, one proof attempt, nothing more.
            fresh = await db.first_use(challenge.sig_hash, challenge.expires_at)
        except Exception as exc:
            log.error("store failed %s", type(exc).__name__)
            refuse(Reason.STORE_FAILED)
            return reply(RESTING, 503)
        if not fresh:
            refuse(Reason.REPLAYED)
            return reply({"error": ANTI_BOT}, 400)
        try:
            sub = Submission.model_validate(parsed)
        except ValidationError:
            refuse(Reason.INVALID_ANSWER)
            return reply({"error": "Invalid submission."}, 422)
        if sub.website:  # honeypot: look like success, store nothing
            refuse(Reason.HONEYPOT)
            return reply({"ok": True})
        try:
            proven = await captcha.prove(challenge)
        except Busy:
            refuse(Reason.BUSY)
            return reply(RESTING, 503)
        if not proven:
            refuse(Reason.BAD_PROOF)
            return reply({"error": ANTI_BOT}, 400)
        # The wider blocks' valid-challenge buckets are charged only for a proof that checked
        # out, so junk with a signed (free) challenge cannot drain them for its neighbours.
        if not submit_limit.allow_blocks(client):
            refuse(Reason.RATE_LIMITED, Scope.BLOCK)
            return reply(RESTING, 429)
        if captcha.age_s(challenge) < settings.min_fill_s:  # too fast to be a person
            refuse(Reason.TOO_FAST)
            return reply({"ok": True})
        if not quota.reserve(client):  # re-checked now: concurrent proofs may have filled it
            refuse(Reason.BLOCK_QUOTA)
            return reply(RESTING, 429)
        try:
            stored = await db.insert(sub, settings.daily_cap)
        except Exception as exc:
            quota.release(client)
            log.error("insert failed %s", type(exc).__name__)
            refuse(Reason.STORE_FAILED)
            return reply(RESTING, 503)
        if not stored.stored:
            quota.release(client)
            full_day = stored.day  # the day the insert counted, which may not be today any more
            refuse(Reason.DAILY_CAP)
            return reply(RESTING, 429)
        metrics.stored()
        return reply({"ok": True})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def app_factory() -> FastAPI:
    """uvicorn --factory entry point."""
    logging.getLogger("uvicorn.access").disabled = True
    return create_app(Settings.from_env())
