"""The HTTP trigger API: one POST that runs the decision `auto run` would make.

Immich's Workflows can call an external URL when something happens in the library.
This is the URL. The server decides what to generate, through exactly the machinery the
nightly timer and the CLI already use. Its one parameter, `?force=true`, marks a call
somebody made by hand: like `auto run --force`, it skips the cooldown and starts none.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from immich_memories.automation.last_trigger import record_trigger
from immich_memories.automation.lease import AutomationAlreadyRunningError
from immich_memories.automation.models import AutoOutcome, AutoRunResult
from immich_memories.automation.runner import AutoRunner, StartedAutoRun
from immich_memories.automation.state_store import AutomationStateStore
from immich_memories.config import get_config
from immich_memories.config.loader import loaded_config_file
from immich_memories.db import open_store
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.web.auth import (
    is_auth_enabled,
    presented_trigger_token,
    trigger_token_matches,
)

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

logger = logging.getLogger(__name__)

TRIGGER_PATH = "/api/trigger"

# What the attempt history records for a run somebody asked for over HTTP, so
# `auto status` and /health can tell it apart from the nightly wake.
TRIGGER_REASON = "http trigger"

# The query parameter a by-hand call carries. Only these values mean yes: anything
# else, a typo included, is the scheduled call the endpoint has always answered.
FORCE_PARAM = "force"
_YES = frozenset({"true", "1", "yes"})

# The run fields a caller polling for its artifact actually needs. The full record
# carries host paths and person names that this contract has no reason to promise.
_RUN_FIELDS = (
    "run_id",
    "status",
    "created_at",
    "completed_at",
    "last_phase",
    "output_duration_seconds",
    "delivery_status",
    "immich_asset_id",
)


def trigger_enabled(config: Config) -> bool:
    """Whether anything at all authenticates a caller of the trigger API.

    With neither authentication nor a token the routes answer 404: this process
    holds an Immich API key, and nobody who merely reached the port may spend it.
    """
    return is_auth_enabled(config.auth) or bool(config.server.trigger_token)


def _authorized(request: Request, config: Config) -> bool:
    """Whether this request may start work, by token or by the session behind it."""
    if presented := presented_trigger_token(request.headers):
        return trigger_token_matches(presented, config.server.trigger_token)
    # Nothing offered. With auth on, the middleware has already proven a session
    # got this far; with auth off, a token was the only thing that could have.
    return is_auth_enabled(config.auth)


def _submit_to_background(started: StartedAutoRun) -> None:
    """Run the accepted decision off the request path.

    A generation blocks for up to two hours, so it goes to a worker thread. The thread starts
    here, before the answer: a task left for a later turn of the event loop was cancelled
    unstarted when that loop shut down, and the attempt kept its lease while never running.
    """
    threading.Thread(target=_execute, args=(started,), name="automation-trigger").start()


def _execute(started: StartedAutoRun) -> None:
    run_accepted(started)


def run_accepted(started: StartedAutoRun) -> AutoRunResult:
    """Execute one accepted decision, leaving its record to the runner.

    A forced attempt skips the cooldown here, as `auto run --force` does.
    """
    result = started.execute(force=started.attempt.forced)
    logger.info("Triggered automation: %s (%s)", result.outcome.value, result.reason)
    return result


def _forced(request: Request) -> bool:
    """Whether the caller marked this call as made by hand."""
    return request.query_params.get(FORCE_PARAM, "").strip().lower() in _YES


def _start(config: Config, *, forced: bool) -> StartedAutoRun | None:
    """Take the automation lease, or None when another run already holds it."""
    try:
        started = AutoRunner(config, config_path=loaded_config_file()).start_one(
            reason=TRIGGER_REASON, forced=forced
        )
    except AutomationAlreadyRunningError:
        return None
    record_trigger(config)
    return started


def _active_attempt_id(config: Config) -> str | None:
    """The id of the run holding the lease, as far as durable history can tell."""
    last = AutomationStateStore(open_store(config)).get_last_attempt()
    return last.id if last is not None and last.outcome is AutoOutcome.RUNNING else None


def _attempt_payload(config: Config, attempt_id: str) -> dict[str, Any] | None:
    """One attempt's live state, plus its run record once generation produced one."""
    attempt = AutomationStateStore(open_store(config)).get_attempt(attempt_id)
    if attempt is None:
        return None
    return {
        "attempt_id": attempt.id,
        "state": attempt.outcome.value,
        "reason": attempt.reason,
        "started_at": attempt.started_at.isoformat(),
        "finished_at": attempt.finished_at.isoformat() if attempt.finished_at else None,
        # The generation subprocess reports its pipeline phase back to this row,
        # so a caller polling mid-run sees where it is rather than just "running".
        "phase": attempt.last_phase.value if attempt.last_phase else None,
        "memory_type": attempt.memory_type,
        # Already sanitized by the runner before it was persisted.
        "error": attempt.error,
        "run": _run_payload(config, attempt.id, attempt.run_id),
    }


def _run_payload(config: Config, attempt_id: str, run_id: str | None) -> dict[str, Any] | None:
    """The attempt's run: the one it finished with, or the one its child has open now."""
    database = RunDatabase(open_store(config))
    # The attempt names its run only when it ends; mid-run the child's row already says
    # which attempt opened it, as /api/v1/automation/attempts reads it too.
    run = (
        database.get_run(run_id)
        if run_id is not None
        else database.get_run_by_automation_attempt(attempt_id)
    )
    if run is None:
        return None
    record = run.to_dict()
    return {field: record[field] for field in _RUN_FIELDS}


def _refused(config: Config, request: Request) -> JSONResponse | None:
    """The response an ineligible caller gets, or None to let the request through."""
    if not trigger_enabled(config):
        return JSONResponse({"detail": "trigger API is not enabled"}, status_code=404)
    if not _authorized(request, config):
        return JSONResponse({"detail": "invalid trigger token"}, status_code=401)
    return None


def register_trigger_routes(
    server: Any,
    *,
    submit: Callable[[StartedAutoRun], None] = _submit_to_background,
) -> None:
    """Attach the trigger API to a server, with `submit` running accepted decisions."""

    async def trigger(request: Request) -> JSONResponse:
        config = get_config()
        if refused := _refused(config, request):
            return refused

        started = await asyncio.to_thread(_start, config, forced=_forced(request))
        if started is None:
            active = await asyncio.to_thread(_active_attempt_id, config)
            return JSONResponse(
                {"detail": "a run is already active", "attempt_id": active},
                status_code=409,
            )

        submit(started)
        return JSONResponse(
            {
                "status": "accepted",
                "attempt_id": started.attempt.id,
                "status_url": f"{TRIGGER_PATH}/{started.attempt.id}",
                "forced": started.attempt.forced,
            },
            status_code=202,
        )

    async def trigger_status(request: Request) -> JSONResponse:
        config = get_config()
        if refused := _refused(config, request):
            return refused

        attempt_id = request.path_params["attempt_id"]
        payload = await asyncio.to_thread(_attempt_payload, config, attempt_id)
        if payload is None:
            return JSONResponse({"detail": "unknown attempt"}, status_code=404)
        return JSONResponse(payload)

    server.add_api_route(TRIGGER_PATH, trigger, methods=["POST"])
    server.add_api_route(f"{TRIGGER_PATH}/{{attempt_id}}", trigger_status, methods=["GET"])
