"""Suggestions: what `auto suggest` would make next, and running one as `auto run` would."""

from __future__ import annotations

import threading
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from immich_memories.automation.candidates import DEFAULT_SUGGESTION_LIMIT
from immich_memories.automation.failure_backoff import backoff_label
from immich_memories.automation.lease import AutomationAlreadyRunningError
from immich_memories.automation.models import AutoOutcome
from immich_memories.automation.reasons import Day, Reason, Value
from immich_memories.automation.runner import AutoRunner
from immich_memories.automation.state_store import AutomationStateStore
from immich_memories.config.loader import Config, loaded_config_file
from immich_memories.db import open_store
from immich_memories.tracking import RunDatabase
from immich_memories.web.answer_cache import AnswerCache, Cached
from immich_memories.web.dependencies import answers, current_config
from immich_memories.web.schemas import ReasonDay, ReasonText, Skipped, Suggestion, Suggestions

router = APIRouter(prefix="/api/v1", tags=["suggestions"])

# The attempt's reason, so a run somebody clicked for is not read as a nightly wake.
SUGGESTION_REASON = "web suggestion"


class RunSuggestion(BaseModel):
    memory_key: str
    dry_run: bool = False


class AttemptView(BaseModel):
    id: str
    outcome: str
    phase: str | None
    reason: str
    run_id: str | None


def automation(config: Annotated[Config, Depends(current_config)]) -> Any:
    """The runner the scheduler, `auto run` and the HTTP trigger share."""
    return AutoRunner(config, config_path=loaded_config_file())


def reason_text(text: str) -> ReasonText:
    """What the client translates: the reason's template and values, or a plain text as it is."""
    if not isinstance(text, Reason):
        return ReasonText(template=text)
    return ReasonText(
        template=text.template, params={name: _sent(value) for name, value in text.params.items()}
    )


def _sent(value: Value) -> int | str | ReasonDay | list[ReasonText]:
    if isinstance(value, tuple):
        return [reason_text(item) for item in value]
    if isinstance(value, Reason):
        return [reason_text(value)]
    return ReasonDay(day=value.day, style=value.style) if isinstance(value, Day) else value


def _skipped(label: str, rule: str) -> Skipped:
    return Skipped(
        label=label, rule=rule, label_text=reason_text(label), rule_text=reason_text(rule)
    )


def _discover(runner: Any) -> Suggestions:
    found = runner.suggest(limit=DEFAULT_SUGGESTION_LIMIT) or []
    skipped = [
        _skipped(item.candidate.reason, item.rule) for item in runner.last_variety_decision.rejected
    ] + [_skipped(backoff_label(key), reason) for key, reason in runner.last_backoff_skips.items()]
    return Suggestions(
        candidates=[
            Suggestion(
                memory_key=c.memory_key,
                memory_type=c.memory_type,
                category=c.category.value,
                reason=c.reason,
                reason_text=reason_text(c.reason),
                person_names=list(c.person_names),
                date_range_start=c.date_range_start.isoformat(),
                date_range_end=c.date_range_end.isoformat(),
                asset_count=c.asset_count,
            )
            for c in found
        ],
        skipped=skipped,
        notes=list(runner.last_notes),
        note_texts=[reason_text(note) for note in runner.last_notes],
        error=runner.last_suggest_status.error,
    )


def suggestions_answer(cache: AnswerCache, runner: Any, *, refresh: bool = False) -> Cached:
    """The last discovery from the answer cache, run again behind the page when due."""
    return cache.read(
        "suggestions", lambda: _discover(runner).model_dump(mode="json"), refresh=refresh
    )


@router.get("/suggestions", response_model=Suggestions)
def suggestions(
    request: Request,
    runner: Annotated[Any, Depends(automation)],
    cache: Annotated[AnswerCache, Depends(answers)],
    config: Annotated[Config, Depends(current_config)],
    refresh: bool = False,
) -> Suggestions:
    """Up to ten candidates and why the others were set aside, from the last discovery.

    Discovery reads the library and takes a while; the last list comes back at once and a fresh
    one is worked out behind it when it is a day old or `refresh` asks -- but only a page on
    this origin may ask: a visited site must not be able to start discovery through a
    top-level navigation.
    """
    from immich_memories.web.request_origin import cross_site_request

    if refresh and cross_site_request(dict(request.headers), config):
        refresh = False
    got = suggestions_answer(cache, runner, refresh=refresh)
    body = (
        Suggestions.model_validate(got.value)
        if got.value
        else Suggestions(candidates=[], skipped=[], error=None)
    )
    return body.model_copy(
        update={
            "computed_at": got.computed_at,
            "refreshing": got.refreshing,
            "error": got.error or body.error,
        }
    )


@router.post("/suggestions/run", response_model=AttemptView, status_code=202, responses={409: {}})
def run_suggestion(
    choice: RunSuggestion, runner: Annotated[Any, Depends(automation)]
) -> AttemptView | JSONResponse:
    """Start the candidate as `auto run` would: a lease, an attempt, the real CLI child."""
    try:
        started = runner.start_one(reason=SUGGESTION_REASON, dry_run=choice.dry_run, forced=True)
    except AutomationAlreadyRunningError:
        return JSONResponse({"detail": "Automation is already running."}, status_code=409)
    # WHY a thread: a generation runs for up to two hours; the page follows the attempt.
    # A film somebody picked is made now, as `auto run --candidate KEY --force` would make
    # it: the cooldown paces the timer and this film doesn't start it, the rotation rules
    # still hold.
    threading.Thread(
        target=started.execute,
        kwargs={"candidate_key": choice.memory_key, "dry_run": choice.dry_run, "force": True},
        daemon=True,
    ).start()
    return AttemptView(
        id=started.attempt.id, outcome="running", phase=None, reason=SUGGESTION_REASON, run_id=None
    )


@router.get("/automation/attempts/{attempt_id}", response_model=AttemptView)
def read_attempt(
    attempt_id: str, config: Annotated[Config, Depends(current_config)]
) -> AttemptView:
    """Where an automation attempt stands, and the run it opened, even a failed one."""
    attempt = AutomationStateStore(open_store(config)).get_attempt(attempt_id)
    if attempt is None:
        raise HTTPException(404, "No such attempt.")
    run_id = attempt.run_id
    if run_id is None:
        record = RunDatabase(open_store(config)).get_run_by_automation_attempt(attempt.id)
        run_id = record.run_id if record else None
    return AttemptView(
        id=attempt.id,
        outcome="dry_run" if attempt.outcome is AutoOutcome.DRY_RUN else attempt.outcome.value,
        phase=attempt.last_phase.label if attempt.last_phase else None,
        reason=attempt.error or attempt.reason,
        run_id=run_id,
    )
