"""Durable, isolated selection attempts with a process-owned liveness lease."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from immich_memories.analysis.llm.metrics import LLMCounters, collecting
from immich_memories.analysis.llm.usage_record import write_llm_usage
from immich_memories.db.leases import Lease
from immich_memories.operations.attempt_size import record_attempt_size
from immich_memories.operations.cancellation import PipelineCancelled
from immich_memories.operations.cut_progress import ANALYSIS_PHASE, StageClock, StageUpdate
from immich_memories.progress_text import Stage, current_span_name
from immich_memories.security import write_secret_file

# Beside a cut key's attempts: which attempt is the newest, for a reader in another process.
LATEST_ATTEMPT = "latest-attempt.private.json"

# Every picture id the cut was asked about: written once, because the status record is
# rewritten on each progress change and 30k ids made it over a megabyte.
REQUESTED_ASSETS = "requested-assets.private.json"

if TYPE_CHECKING:
    from immich_memories.db import Store

_FIRST_STAGE = StageUpdate(Stage.CUT_EVIDENCE, ANALYSIS_PHASE)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class EditorialAttempt:
    """Keep each run's artifacts separate while semantic caches remain reusable.

    The lease is released by the OS (or, on a PostgreSQL store, by the server when the
    holder's connection drops) even after a crash. A reader can distinguish an interrupted
    run from a slow live run without guessing from its age or PID.
    """

    def __init__(
        self,
        root: Path,
        *,
        request: dict[str, Any],
        store: Store | None = None,
        owed: int | None = None,
        model_reader: bool = True,
    ) -> None:
        """`owed`, the requested pictures that still owe preparation in the store, and
        `model_reader` decide what the opening estimate charges (#3210)."""
        self.root = Path(root)
        self.attempt_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:12]
        self.directory = self.root / "attempts" / self.attempt_id
        request = request.copy()
        self._requested_assets: list[str] | None = request.pop("requested_assets", None)
        if self._requested_assets is not None:
            request["requested_asset_count"] = len(self._requested_assets)
            request["requested_assets_file"] = REQUESTED_ASSETS
        self.record: dict[str, Any] = {
            "schema": "editorial-attempt-v1",
            "attempt_id": self.attempt_id,
            "status": "running",
            "started_at": _now(),
            "stage": _FIRST_STAGE.stage_label,
            "progress": _FIRST_STAGE.as_record(),
            "request": request,
            "restart": "Run the same request; completed exact judgments remain reusable.",
        }
        self._lease = _attempt_lease(self.directory, self.attempt_id, store)
        self._stage_clock = self._clock_for(request, owed=owed, model_reader=model_reader)
        self._usage_scope = ExitStack()
        self._usage: LLMCounters | None = None

    def _clock_for(
        self,
        request: Mapping[str, Any],
        *,
        owed: int | None,
        model_reader: bool,
    ) -> StageClock:
        """Budget this cut from the last comparable run, for the work this one still owes."""
        from immich_memories.tracking import timing
        from immich_memories.tracking.forecast_reference import render_durations, stage_plan
        from immich_memories.tracking.run_observations import current_tracker
        from immich_memories.tracking.span_store import SpanStore

        collected = timing.active()
        profile = collected.diagnostics.get("progress_profile") if collected else None
        pictures = request.get("requested_asset_count") or None
        future = None
        plan = None
        tracker = current_tracker()
        if tracker is not None and tracker.current_run is not None:
            history = SpanStore(tracker.db.store).latest(
                tracker.current_run.source, prefix="stage.", profile=profile
            )
            if history:
                # A run measured before stages had keys still estimates this one.
                plan = stage_plan(
                    [
                        replace(span, name=current_span_name(span.name))
                        for span in history.spans
                        if span.name.startswith("stage.")
                    ],
                    pictures=pictures,
                    owed=owed,
                    model_reader=model_reader,
                )
            if collected and collected.diagnostics.get("progress_request", {}).get("film"):
                future = render_durations(
                    SpanStore(tracker.db.store).latest(
                        tracker.current_run.source,
                        prefix="render.",
                        profile=profile,
                    )
                )
        return StageClock(plan=plan, items=pictures, owed=owed, future=future)

    def __enter__(self) -> EditorialAttempt:
        self.directory.mkdir(parents=True, mode=0o700)
        self._lease.acquire(wait=True)
        try:
            self._usage = self._usage_scope.enter_context(collecting())
            if self._requested_assets is not None:
                write_secret_file(
                    self.directory / REQUESTED_ASSETS, json.dumps(self._requested_assets)
                )
            self._save()
            from immich_memories.operations.run_index import record_run_attempt
            from immich_memories.tracking.run_observations import current_tracker

            if tracker := current_tracker():
                record_run_attempt(tracker.run_id, self.directory, "", store=tracker.db.store)
            write_secret_file(
                self.root / LATEST_ATTEMPT,
                json.dumps({"attempt_id": self.attempt_id, "directory": str(self.directory)}),
            )
        except BaseException:
            self._usage_scope.close()
            self._lease.release()
            raise
        return self

    def stage(self, update: StageUpdate | str) -> StageUpdate:
        """Record where the run is: the sentence for a row, the numbers for a bar."""
        if isinstance(update, str):
            update = StageUpdate(update)
        previous = StageUpdate.from_record(self.record["progress"])
        if previous and previous.identity == update.identity and previous.done == update.done:
            return previous  # The lease proves liveness; no disk heartbeat needed.
        update = self._stage_clock.measure(update)
        if previous and previous.pass_id and previous.pass_id != update.pass_id:
            history = self.record.setdefault("stage_history", [])
            history.append(previous.history_record())
            del history[:-24]
        self.record["stage"] = update.stage_label
        self.record["progress"] = update.as_record()
        self._save()
        return update

    def complete(
        self,
        *,
        selected: int,
        outcome: str = "complete",
        duration_realization: dict | None = None,
        calls_by_stage: Mapping[str, Any] | None = None,
        reason: str | None = None,
        admission_drops: Mapping[str, Any] | None = None,
    ) -> None:
        self.record.update(status="complete", outcome=outcome, selected_carriers=selected)
        self.record["progress"]["forecast"] = self._stage_clock.complete()
        if duration_realization is not None:
            self.record["duration_realization"] = duration_realization
        if calls_by_stage is not None:
            self.record["calls_by_stage"] = dict(calls_by_stage)
        # Why an empty cut is empty, when the structure result knows a specific reason
        # (a people condition excluded the whole pool, #1954): read by the web run page
        # and the automation runner, not just the CLI's own stdout.
        if reason is not None:
            self.record["reason"] = reason
        # What admission dropped when nothing was left to choose from, so the web Create page
        # can say why the cut is empty and offer the setting that keeps the pictures.
        if admission_drops is not None:
            self.record["admission_drops"] = dict(admission_drops)

    def _save(self) -> None:
        write_llm_usage(self.directory, self._usage)
        self.record["updated_at"] = _now()
        write_secret_file(
            self.directory / "status.private.json",
            json.dumps(self.record, ensure_ascii=False),
        )

    def __exit__(self, _exc_type, exc, traceback) -> None:
        self._stage_clock.finish()
        try:
            if exc is not None:
                self.record["status"] = (
                    "cancelled"
                    if isinstance(exc, (PipelineCancelled, KeyboardInterrupt))
                    else "failed"
                )
                self.record["error_type"] = type(exc).__name__
            elif self.record["status"] == "running":
                self.record["status"] = "incomplete"
            self.record["finished_at"] = _now()
            self._save()
            record_attempt_size(self.directory)
        finally:
            self._usage_scope.close()
            self._lease.release()


def _attempt_lease(directory: Path, attempt_id: str, store: Store | None) -> Lease:
    return Lease(f"editorial-attempt:{attempt_id}", directory / ".lease", store)


# directory -> (monotonic time of the probe, whether another process held the lease)
_LEASE_PROBES: dict[Path, tuple[float, bool]] = {}


def _held_elsewhere(directory: Path, attempt_id: str, store: Store | None, ttl: float) -> bool:
    now = time.monotonic()
    if ttl > 0 and (seen := _LEASE_PROBES.get(directory)) and now - seen[0] < ttl:
        return seen[1]
    held = _attempt_lease(directory, attempt_id, store).held_elsewhere()
    if ttl > 0:
        _LEASE_PROBES[directory] = (now, held)
    return held


def read_editorial_attempt(
    directory: Path, store: Store | None = None, *, lease_ttl: float = 0.0
) -> dict[str, Any]:
    """Read truthful liveness without changing an attempt's historical record.

    A poller passes `lease_ttl` to reuse a lease probe for that many seconds; the default
    probes every time.
    """
    record = json.loads((directory / "status.private.json").read_text())
    if record.get("status") != "running":
        return record
    if _held_elsewhere(directory, record["attempt_id"], store, lease_ttl):
        return record
    return record | {
        "status": "interrupted",
        "reason": "Planning process no longer owns its lease",
    }


def window_origin_note(directory: Path) -> str:
    """How a run came by a window nobody typed, or nothing when the dates were asked for."""
    try:
        request = json.loads((directory / "status.private.json").read_text()).get("request")
    except (OSError, ValueError):
        return ""
    origin = request.get("window_origin") if isinstance(request, dict) else None
    return f"Window: nobody typed one — {origin}" if origin else ""
