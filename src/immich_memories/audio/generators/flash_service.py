"""A small HTTP service that makes ACE Music V1 Flash takes for other hosts.

Flash runs on the machine that holds it (a Mac with the weights and `.venv-flash`); a cluster
that cannot run it points `advanced.ace_step.flash_api_url` here. The service is an always-on
light process: it holds no model. Each take runs `flash_worker` in the Flash environment, exactly
as a local film does, and the worker's exit frees the model, so an idle service costs a few MB.

One take at a time, and a second request is told it is busy (409) so the client waits and asks
again. A take is a job: `POST /v1/takes` answers 202 with an id, `GET /v1/takes/<id>` says how it
is going and `GET /v1/takes/<id>/audio` returns the WAV. A job, not one long response, because a
take runs from half a minute to several and a proxy or an ingress cuts a request that long.

A take can also stop at the score (`score_only`), or play a given one (`score`, at its `bpm`). That
is all the service knows about music for films: the app decides what the score should be. `/health`
says what this version can do (`flash_contract`), and a field it doesn't know is refused by name.

Run it with the app's Python from the checkout that has `make install-flash` done:

    python -m immich_memories.audio.generators.flash_service

Environment: `FLASH_SERVICE_HOST` (default 127.0.0.1), `FLASH_SERVICE_PORT` (default 8002),
`FLASH_SERVICE_TOKEN` or `FLASH_SERVICE_TOKEN_FILE` (a bearer token; none means no auth),
`FLASH_SERVICE_TAKE_TIMEOUT` (seconds per take, default 1800, plus 30 for each second asked).
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.base import GenerationFailure
from immich_memories.audio.generators.flash_contract import CAN, CONTRACT
from immich_memories.audio.generators.flash_tempo import tempo_band
from immich_memories.audio.generators.music_take import take_timeout

logger = logging.getLogger(__name__)

DEFAULT_PORT = 8002
DEFAULT_TAKE_TIMEOUT_SECONDS = 1800
# How long a busy client is told to wait before it asks again.
BUSY_RETRY_SECONDS = 10
# A finished take stays fetchable this long; a client deletes it after downloading.
RETAIN_SECONDS = 3600
# Mostly the score: about 70 bytes a second of music, so hours of it.
_MAX_BODY_BYTES = 1024 * 1024
_MIN_TAKE_SECONDS = 5
_KEY = re.compile(r"^[A-G][#b♯♭]? (major|minor)$")
_TIME_SIGNATURES = ("2", "3", "4", "6")
_MOOD_OR_STYLE = re.compile(r"^[a-z0-9_ -]{0,40}$")
_FIELD_NAME = re.compile(r"^[a-z0-9_]{1,40}$")

Runner = Callable[["Take", Path], dict[str, Any]]


class BadTake(ValueError):  # noqa: N818
    """A request the service refuses; the message says what is wrong, never echoes a value."""


@dataclass(frozen=True)
class Take:
    """One validated take: what `flash_backend.take_fields` sends."""

    caption: str
    keyscale: str
    timesignature: str
    duration: float
    seed: int | None
    bpm_band: tuple[int, int]
    mood: str = ""
    style: str = ""
    # Stop once Flash has written the score.
    score_only: bool = False
    # Play this score, at this tempo, instead of one Flash writes.
    score: str = ""
    bpm: int | None = None

    def fields(self) -> dict[str, Any]:
        """The same fields as `flash_backend.take_fields`, for `flash_backend.worker_payload`."""
        return {
            "caption": self.caption,
            "keyscale": self.keyscale,
            "timesignature": self.timesignature,
            "duration": self.duration,
            "seed": self.seed,
            "bpm_band": list(self.bpm_band),
            **({"score_only": True} if self.score_only else {}),
            **({"score": self.score, "bpm": self.bpm} if self.score else {}),
        }


_KNOWN_FIELDS = frozenset(field.name for field in fields(Take))


def parse_take(body: object) -> Take:
    """Validate a request body into a `Take`; raises `BadTake` naming the first wrong field."""
    if not isinstance(body, dict):
        raise BadTake("the body must be a JSON object")
    _refuse_unknown(body)
    caption = body.get("caption")
    if not isinstance(caption, str) or not caption.strip() or len(caption) > 4000:
        raise BadTake("caption must be a non-empty string of at most 4000 characters")
    key = body.get("keyscale")
    if not isinstance(key, str) or not _KEY.match(key):
        raise BadTake("keyscale must be a note and a mode, for example 'C major'")
    meter = body.get("timesignature")
    if meter not in _TIME_SIGNATURES:
        raise BadTake(f"timesignature must be one of {', '.join(_TIME_SIGNATURES)}")
    mood, style = body.get("mood", ""), body.get("style", "")
    if not all(isinstance(x, str) and _MOOD_OR_STYLE.match(x) for x in (mood, style)):
        raise BadTake("mood and style must be short lowercase words")
    band = _parse_band(body.get("bpm_band"), mood, style)
    return Take(
        caption=caption,
        keyscale=key,
        timesignature=meter,
        duration=_parse_duration(body.get("duration")),
        seed=_parse_seed(body.get("seed")),
        bpm_band=band,
        mood=mood,
        style=style,
        **_parse_score(body, band),
    )


def _refuse_unknown(body: dict[str, Any]) -> None:
    """Name what a newer app asked for, so it is never dropped without a word."""
    if unknown := body.keys() - _KNOWN_FIELDS:
        named = sorted(name if _FIELD_NAME.match(name) else "(unreadable)" for name in unknown)
        raise BadTake(f"this service does not know: {', '.join(named)}")


def _parse_duration(duration: object) -> float:
    if (
        isinstance(duration, bool)
        or not isinstance(duration, int | float)
        or not math.isfinite(duration)
        or duration < _MIN_TAKE_SECONDS
    ):
        raise BadTake(f"duration must be at least {_MIN_TAKE_SECONDS} seconds")
    return float(duration)


def _parse_seed(seed: object) -> int | None:
    if seed is None:
        return None
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise BadTake("seed must be an integer from 0 to 2147483647, or null")
    return seed


def _parse_score(body: dict[str, Any], band: tuple[int, int]) -> dict[str, Any]:
    """Whether the run stops at the score or plays a given one, and at what tempo."""
    score_only, score, bpm = body.get("score_only", False), body.get("score"), body.get("bpm")
    if not isinstance(score_only, bool):
        raise BadTake("score_only must be true or false")
    if (score, bpm) == (None, None):
        return {"score_only": score_only}
    if not isinstance(score, str) or not score.strip():
        raise BadTake("score must be a non-empty string, and bpm goes with one")
    if score_only:
        raise BadTake("score_only writes a score; it cannot be given one")
    if isinstance(bpm, bool) or not isinstance(bpm, int) or not band[0] <= bpm <= band[1]:
        raise BadTake("a score needs its bpm, an integer inside bpm_band")
    return {"score": score, "bpm": bpm}


def _parse_band(band: object, mood: str, style: str) -> tuple[int, int]:
    """The tempo band the take stays in: the one given, else the mood's and style's own."""
    if band is None:
        return tempo_band(mood, style)
    if (
        not isinstance(band, list)
        or len(band) != 2
        or not all(isinstance(x, int) and not isinstance(x, bool) for x in band)
        or not 30 <= band[0] <= band[1] <= 300
    ):
        raise BadTake("bpm_band must be two integers from 30 to 300, the slower first")
    return band[0], band[1]


@dataclass
class Job:
    """One take in flight or finished."""

    id: str
    take: Take
    directory: Path
    state: str = "running"
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    error: str = ""
    result: dict[str, Any] = field(default_factory=dict)

    @property
    def audio_path(self) -> Path:
        return self.directory / "take.wav"

    def describe(self) -> dict[str, Any]:
        """What `GET /v1/takes/<id>` answers."""
        end = self.finished if self.finished is not None else time.monotonic()
        body: dict[str, Any] = {
            "id": self.id,
            "state": self.state,
            "elapsed_seconds": round(end - self.started, 1),
        }
        if self.state == "failed":
            body["error"] = self.error
        if self.state == "done":
            # All the run produced but where it was written, which is this host's own business.
            body["result"] = {k: v for k, v in self.result.items() if k != "audio_path"}
        return body


class FlashService:
    """Runs takes one at a time and keeps their results until they are fetched or expire."""

    def __init__(
        self,
        runner: Runner,
        *,
        token: str | None = None,
        ready: Callable[[], bool] = flash_environment.is_ready,
        workdir: Path | None = None,
        retain_seconds: float = RETAIN_SECONDS,
    ):
        self._runner = runner
        self.token = token or None
        self._ready = ready
        self._root = workdir or Path(tempfile.mkdtemp(prefix="flash-service-"))
        self._root.mkdir(parents=True, exist_ok=True)
        self._retain = retain_seconds
        self._jobs: dict[str, Job] = {}
        self._table = threading.Lock()
        # Held for the whole of a take: the one-at-a-time rule.
        self._busy = threading.Lock()

    def health(self) -> dict[str, Any]:
        """Whether this host can make a take now, and whether it is making one."""
        return {
            "status": "ok" if self._ready() else "unavailable",
            "busy": self._busy.locked(),
            "engine": "ACE Music V1 Flash",
            "contract": CONTRACT,
            "can": list(CAN),
            # Apps from before the contract read this one alone.
            "any_length": True,
        }

    def submit(self, take: Take) -> Job | None:
        """Start a take in a thread, or return None when one is already running."""
        if not self._busy.acquire(blocking=False):
            return None
        try:
            self._expire()
            job = Job(secrets.token_urlsafe(12), take, Path(tempfile.mkdtemp(dir=self._root)))
            with self._table:
                self._jobs[job.id] = job
            threading.Thread(target=self._run, args=(job,), daemon=True).start()
        except BaseException:
            self._busy.release()
            raise
        return job

    def job(self, job_id: str) -> Job | None:
        with self._table:
            return self._jobs.get(job_id)

    def forget(self, job_id: str) -> bool:
        """Drop a job and its audio; False when there is no such finished job."""
        with self._table:
            job = self._jobs.get(job_id)
            if job is None or job.state == "running":
                return False
            del self._jobs[job_id]
        shutil.rmtree(job.directory, ignore_errors=True)
        return True

    def _run(self, job: Job) -> None:
        try:
            job.result = self._runner(job.take, job.audio_path)
            job.state = "done"
            logger.info("take %s done in %.0f s", job.id, time.monotonic() - job.started)
        except GenerationFailure as exc:
            self._fail(job, exc.reason or "the worker failed")
        except Exception as exc:
            # WHY broad: any failure of a take is that job's failure, not the service's. The
            # type is logged, never the text, which can carry a path.
            self._fail(job, type(exc).__name__)
        finally:
            job.finished = time.monotonic()
            self._busy.release()

    @staticmethod
    def _fail(job: Job, reason: str) -> None:
        job.state, job.error = "failed", reason
        logger.warning("take %s failed: %s", job.id, reason)

    def _expire(self) -> None:
        now = time.monotonic()
        with self._table:
            old = [
                j.id for j in self._jobs.values() if j.finished and now - j.finished > self._retain
            ]
        for job_id in old:
            self.forget(job_id)


def default_runner(
    timeout_seconds: float,
    *,
    rungs: Callable[[], tuple[Any, ...]] | None = None,
    python: Callable[[], Path | None] = flash_environment.flash_python,
) -> Runner:
    """The runner that makes a take with the worker on this host's best rung, then lighter ones."""
    from immich_memories.audio.generators import flash_backend
    from immich_memories.audio.generators.ace_step_model_choice import flash_rungs, measure_host

    def run(take: Take, output: Path) -> dict[str, Any]:
        interpreter = python()
        if interpreter is None:
            raise GenerationFailure("Flash is not installed", reason="Flash is not installed")
        plans = (rungs or (lambda: flash_rungs(measure_host())))()
        if not plans:
            raise GenerationFailure("host too small", reason="this host cannot hold Flash")
        failure: GenerationFailure | None = None
        for plan in plans:
            payload = flash_backend.worker_payload(
                take.fields(), flash_environment.models_dir(), plan, output
            )
            try:
                return flash_backend.run_worker(
                    interpreter, payload, take_timeout(timeout_seconds, take.duration)
                )
            except GenerationFailure as exc:
                logger.warning("Flash rung %s failed: %s", plan.name, exc.reason)
                failure = exc
        assert failure is not None  # noqa: S101 - plans is non-empty
        raise failure

    return run


class _Handler(BaseHTTPRequestHandler):
    """One request. `http.server` builds it per request and runs it from the constructor."""

    server_version = "FlashService"  # noqa: V107

    def __init__(self, service: FlashService, *args: Any, **kwargs: Any):
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: V105
        # The default writes the client address and the request line; the path carries a job id.
        logger.debug("%s %s", self.command, self.path.split("?")[0])

    def _json(self, status: int, body: dict[str, Any], headers: dict[str, str] | None = None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self) -> bool:
        if not self.service.token:
            return True
        given = self.headers.get("Authorization", "")
        if hmac.compare_digest(given.encode(), f"Bearer {self.service.token}".encode()):
            return True
        self._json(HTTPStatus.UNAUTHORIZED, {"error": "a bearer token is required"})
        return False

    def do_GET(self) -> None:  # noqa: V105
        if self.path == "/health":
            health = self.service.health()
            self._json(
                HTTPStatus.OK if health["status"] == "ok" else HTTPStatus.SERVICE_UNAVAILABLE,
                health,
            )
        elif self._authorised():
            self._get_take()

    def _get_take(self) -> None:
        job_id, tail = _take_path(self.path)
        job = self.service.job(job_id) if job_id else None
        if job is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "no such take"})
        elif tail == "":
            self._json(HTTPStatus.OK, job.describe())
        elif job.state == "done" and job.audio_path.is_file():
            self._audio(job)
        else:
            self._json(HTTPStatus.CONFLICT, {"error": "the take has no audio", **job.describe()})

    def _audio(self, job: Job) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(job.audio_path.stat().st_size))
        self.end_headers()
        with job.audio_path.open("rb") as handle:
            # The id in the URL only looks the job up; its folder comes from mkdtemp.
            shutil.copyfileobj(handle, self.wfile)  # nosemgrep: tainted-path-traversal-stdlib

    def do_POST(self) -> None:  # noqa: V105
        if not self._authorised():
            return
        if self.path != "/v1/takes":
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        try:
            take = parse_take(self._body())
        except BadTake as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except _TooLarge:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "the body is too large"})
            return
        job = self.service.submit(take)
        if job is None:
            self._json(
                HTTPStatus.CONFLICT,
                {"error": "busy", "retry_after_seconds": BUSY_RETRY_SECONDS},
                {"Retry-After": str(BUSY_RETRY_SECONDS)},
            )
        else:
            self._json(HTTPStatus.ACCEPTED, job.describe())

    def _body(self) -> object:
        length = int(self.headers.get("Content-Length") or 0)
        if length > _MAX_BODY_BYTES:
            raise _TooLarge
        try:
            return json.loads(self.rfile.read(length) or b"null")
        except ValueError as exc:
            raise BadTake("the body is not JSON") from exc

    def do_DELETE(self) -> None:  # noqa: V105
        if not self._authorised():
            return
        job_id, tail = _take_path(self.path)
        if job_id and tail == "" and self.service.forget(job_id):
            self._json(HTTPStatus.OK, {"deleted": True})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "no such finished take"})


class _TooLarge(Exception):  # noqa: N818
    pass


_TAKE_PATH = re.compile(r"^/v1/takes/([A-Za-z0-9_-]{1,40})(/audio)?$")


def _take_path(path: str) -> tuple[str, str]:
    match = _TAKE_PATH.match(path.split("?")[0])
    return (match.group(1), match.group(2) or "") if match else ("", "")


def make_server(service: FlashService, host: str, port: int) -> ThreadingHTTPServer:
    """The HTTP server for a service; port 0 picks a free one."""
    server = ThreadingHTTPServer((host, port), partial(_Handler, service))
    server.daemon_threads = True  # noqa: V101
    return server


def read_token(environ: dict[str, str] | None = None) -> str | None:
    """The bearer token from `FLASH_SERVICE_TOKEN_FILE` (preferred) or `FLASH_SERVICE_TOKEN`."""
    env = os.environ if environ is None else environ
    if file := env.get("FLASH_SERVICE_TOKEN_FILE"):
        return Path(file).expanduser().read_text().strip() or None
    return env.get("FLASH_SERVICE_TOKEN", "").strip() or None


def main() -> int:
    """Serve until stopped."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    host = os.environ.get("FLASH_SERVICE_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASH_SERVICE_PORT", DEFAULT_PORT))
    timeout = float(os.environ.get("FLASH_SERVICE_TAKE_TIMEOUT", DEFAULT_TAKE_TIMEOUT_SECONDS))
    token = read_token()
    service = FlashService(default_runner(timeout), token=token)
    server = make_server(service, host, port)
    logger.info("Flash service on %s:%d (%s)", host, port, "bearer token" if token else "no token")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
