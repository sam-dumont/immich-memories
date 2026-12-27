"""AutoRunner — decide, execute, and record one automation attempt."""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from immich_memories.api.outage import OutageWatch
from immich_memories.automation.candidate_discovery import (
    CandidateDiscovery,
    ImmichDiscoveryError,
)
from immich_memories.automation.candidates import DEFAULT_SUGGESTION_LIMIT, MemoryCandidate
from immich_memories.automation.delivery_retry import PendingDeliveryRetry, abandon_if_exhausted
from immich_memories.automation.failure_backoff import backoff_label, recently_declined
from immich_memories.automation.interrupted_attempts import as_it_stands, end_interrupted_attempts
from immich_memories.automation.lease import (
    AutomationAlreadyRunningError,
    AutomationLease,
    automation_lease,
)
from immich_memories.automation.library_fill import (
    FillReport,
    fill_after,
    fill_library,
    last_fill,
)
from immich_memories.automation.models import (
    ALREADY_RUNNING,
    COOLDOWN_ACTIVE,
    DECLINED_REASON,
    DRY_RUN_MARK,
    NO_ELIGIBLE_CANDIDATES,
    STALE_CANDIDATE_REASON,
    AutoAction,
    AutomationAttempt,
    AutoOutcome,
    AutoRejection,
    AutoRunResult,
    PassedOver,
    ProcessResult,
)
from immich_memories.automation.notification_state import NotificationStateStore
from immich_memories.automation.notifications import (
    send_configured_notification as _send_notification,
)
from immich_memories.automation.phase_log import log_phase_progress
from immich_memories.automation.start_outage import remember_immich_answered, watch_for_start
from immich_memories.automation.state_store import AutomationStateStore
from immich_memories.automation.status import (
    AutomationStatus,
    SuggestOutcome,
    SuggestStatus,
    cooldown_status,
    is_within_cooldown,
    resolve_cooldown_hours,
)
from immich_memories.automation.variety import ROTATION, VarietyDecision
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.generate_lost_shots import lost_shot_warnings
from immich_memories.operational_warnings import JOINER, render_warning
from immich_memories.operations.auto_output import NOTHING_WORTH_A_FILM, retain_output
from immich_memories.operations.bounded_process import run_bounded_process
from immich_memories.security import configured_secret_values, sanitize_error_message
from immich_memories.tracking import otel
from immich_memories.tracking.models import DeliveryStatus, RunMetadata
from immich_memories.tracking.run_database import RunDatabase

logger = logging.getLogger(__name__)

_GENERATION_TIMEOUT_SECONDS = 7200
_GENERATION_TIMEOUT_REASON = "generation timed out after 2 hours"
_OUTPUT_TAIL_LENGTH = 2000
# Enough films for the rules that look back a week, HTTP-triggered ones included.
_PACING_AUTO_RUNS = 30
# One night tries this many candidates at most. A thin one is only known once its pictures are
# read, which can take an hour on a library nothing has prepared.
MAX_CANDIDATES_PER_RUN = 3


@dataclass(frozen=True)
class StartedAutoRun:
    """A held automation lease plus the durable attempt that owns it.

    WHY this exists apart from `run_one`: an HTTP trigger has to answer with an
    identifier while the generation it started is still hours from finishing, so
    the attempt must become durable before the work runs — and the lease has to
    survive the handover to whatever thread executes it.
    """

    runner: AutoRunner
    attempt: AutomationAttempt
    lease: AutomationLease

    def execute(
        self,
        *,
        force: bool = False,
        cooldown_hours: int | None = None,
        upload: bool = False,
        dry_run: bool = False,
        candidate_key: str | None = None,
    ) -> AutoRunResult:
        """Run the decision this attempt owns, releasing its lease when it ends.

        A scheduled run then keeps preparing the library until its window closes, with the
        lease already released so a film somebody starts meanwhile is never refused.
        """
        try:
            result = self.runner._run_one_under_lease(
                self.attempt,
                force=force,
                cooldown_hours=cooldown_hours,
                upload=upload,
                dry_run=dry_run,
                candidate_key=candidate_key,
            )
        finally:
            self.lease.release()
        if force or dry_run or self.attempt.forced:
            return result
        runner = self.runner
        return fill_after(runner.config, self.attempt, result, runner._lease, runner._fill)


@dataclass(frozen=True)
class _Declined:
    """The child read the period and found nothing worth a film."""

    reason: str


@dataclass(frozen=True)
class _BoundedProcessDetails:
    """Sanitized subprocess output with independent per-stream tail bounds."""

    text: str


def _build_generate_command(
    candidate: MemoryCandidate,
    upload: bool,
    automation_attempt_id: str | None = None,
    config_path: Path | None = None,
    album_name: str | None = None,
    decline_thin: bool = False,
) -> list[str]:
    """Build CLI subprocess command from an exhaustively validated candidate."""
    from immich_memories.automation.generation_request import GenerationRequest

    return GenerationRequest.from_candidate(
        candidate,
        upload,
        automation_attempt_id=automation_attempt_id,
        config_path=config_path,
        album_name=album_name,
        decline_thin=decline_thin,
    ).to_argv()


def _coerce_process_output(value: Any) -> str:
    """Normalize subprocess output from normal and timeout results."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def _safe_tail(value: Any, secrets: tuple[str, ...] = ()) -> str:
    """Sanitize output before retaining only its bounded tail."""
    safe = sanitize_error_message(_coerce_process_output(value))
    for secret in secrets:
        if secret:
            safe = safe.replace(secret, "***")
    return safe[-_OUTPUT_TAIL_LENGTH:]


def _execute_generate(cmd: list[str]) -> ProcessResult:
    """Run one generation subprocess and capture output for config-aware redaction."""
    result = run_bounded_process(
        cmd,
        timeout=_GENERATION_TIMEOUT_SECONDS,
        # WHY: a scheduled run's environment is whatever launchd/systemd handed this
        # process, not the shell's. Passing it explicitly makes what the child sees a
        # stated fact and gives `auto install`'s captured tuning a path through (#573).
        # It also carries the current span, so the child's run joins this trace.
        env=otel.child_environment(),
    )
    return ProcessResult(
        returncode=result.returncode,
        stdout=_coerce_process_output(result.stdout),
        stderr=_coerce_process_output(result.stderr),
    )


class AutoRunner:
    """Orchestrates candidate detection and one-shot generation."""

    def __init__(
        self,
        config: Config,
        execute: Callable[[list[str]], ProcessResult] | None = None,
        config_path: Path | None = None,
        fill: Callable[..., FillReport] = fill_library,
    ):
        self.config = config
        self._fill = fill
        self.db = RunDatabase(open_store(config))
        self.state = AutomationStateStore(open_store(config))
        self.notification_state = NotificationStateStore(open_store(config))
        self.execute = execute or _execute_generate
        self.config_path = config_path
        self.last_variety_decision = VarietyDecision(eligible=[], rejected=[])
        self.last_recent_categories: tuple[str, ...] = ()
        self.last_suggest_status = SuggestStatus()
        self._discovery = CandidateDiscovery(config, self.db, self.state)
        self._prepared_immich_preflight: Any | None = None
        self._prepared_pending_delivery: RunMetadata | None = None
        # Set while a decision runs, so its checks and its choice wait for Immich together.
        self._outage_watch: OutageWatch | None = None

    def _secrets(self) -> tuple[str, ...]:
        """Return configured credential values that must never enter attempt history."""
        return configured_secret_values(self.config)

    def status(
        self,
        cooldown_hours: int | None = None,
        *,
        refresh_suggestion: bool = False,
    ) -> AutomationStatus:
        """Return durable automation state without candidate or scheduler side effects.

        Read-only: an attempt a dead process left `running` is reported interrupted, but
        only a writer (`start_one`, the timer, `auto status`) ends it and notifies.
        """
        if refresh_suggestion:
            try:
                self.suggest(limit=1)
            except ImmichDiscoveryError as exc:
                # Status is a diagnostic surface: a live Immich discovery failure must
                # not hide the durable attempt/run history that explains automation.
                error = _safe_tail(exc, self._secrets()) or "candidate discovery failed"
                self.last_variety_decision = VarietyDecision(eligible=[], rejected=[])
                self.last_suggest_status = SuggestStatus(
                    outcome=SuggestOutcome.DISCOVERY_FAILED,
                    error=error,
                )
                logger.error("Candidate discovery failed while refreshing status: %s", error)
        effective_cooldown = (
            cooldown_hours if cooldown_hours is not None else self.config.automation.cooldown_hours
        )
        recent_runs = self._recent_auto_runs()
        rejection_reasons = tuple(
            dict.fromkeys(item.rule for item in self.last_variety_decision.rejected)
        )
        return AutomationStatus(
            last_attempt=as_it_stands(self.state.get_last_attempt(), self._lease().held_elsewhere),
            last_completed_auto_run=recent_runs[0] if recent_runs else None,
            cooldown=cooldown_status(
                self.db.last_pacing_auto_run(),
                effective_cooldown,
            ),
            recent_categories=tuple(
                run.memory_category for run in recent_runs if run.memory_category is not None
            ),
            rejection_reasons=rejection_reasons,
            suggestion=self.last_suggest_status,
            pending_delivery_count=self.db.count_pending_deliveries(source="auto"),
            oldest_pending_delivery=self.db.get_oldest_pending_delivery(source="auto"),
            notification_health=self.notification_state.get(),
            notification_cooldown_hours=self.config.notifications.cooldown_hours,
            library_fill=last_fill(open_store(self.config)),
            passed_over=tuple(
                recently_declined(self.state.consecutive_failures_by_key(), datetime.now(tz=UTC))
            ),
        )

    def _recent_auto_runs(self) -> list[RunMetadata]:
        """The completed automatic history status shows, asked for or not."""
        return self.db.list_runs(
            limit=ROTATION,
            status="completed",
            source="auto",
            order_by_completion=True,
        )

    def _pacing_auto_runs(self) -> list[RunMetadata]:
        """The films automation made on its own, which the variety rules read.

        A film somebody asked for, by hand or with `--force`, holds back no kind of film.
        """
        return self.db.pacing_auto_runs(limit=_PACING_AUTO_RUNS)

    def _process_details(self, stdout: Any, stderr: Any) -> _BoundedProcessDetails:
        """Format independently bounded stdout and stderr tails for persistence."""
        secrets = self._secrets()
        stdout_tail = _safe_tail(stdout, secrets)
        stderr_tail = _safe_tail(stderr, secrets)
        details: list[str] = []
        if stdout_tail:
            details.append(f"stdout:\n{stdout_tail}")
        if stderr_tail:
            details.append(f"stderr:\n{stderr_tail}")
        return _BoundedProcessDetails("\n".join(details) or "no subprocess output")

    def _proven_output(
        self, attempt_id: str, candidate: MemoryCandidate, output: str | None
    ) -> tuple[RunMetadata, Path] | _Declined | str:
        """This attempt's completed run and its file on disk, or why there is none."""
        matching_run = self.db.get_completed_run_by_automation_attempt(
            attempt_id, memory_key=candidate.memory_key
        )
        if (matching_run is None or not matching_run.output_path) and NOTHING_WORTH_A_FILM in (
            output or ""
        ):
            # A people condition that excluded the whole pool prints its own specific
            # reason after the marker on the same line (#1954); surface it instead of
            # the generic line.
            marker_line = next(
                (line for line in (output or "").splitlines() if NOTHING_WORTH_A_FILM in line), ""
            )
            # A child with no terminal logs the line instead of printing it, behind a
            # timestamp and logger name that carry their own ": ": cut from the marker on.
            specific = marker_line[marker_line.index(NOTHING_WORTH_A_FILM) :].partition(": ")[2]
            specific = specific.strip()
            if matching_run is not None:
                self._withdraw_filmless_run(matching_run)
            return _Declined(
                f"{DECLINED_REASON}: {specific}"
                if specific
                else f"{DECLINED_REASON} in this period"
            )
        if matching_run is None:
            return "no matching completed auto run"
        if not matching_run.output_path:
            return "matching run has no output path"
        output_path = Path(matching_run.output_path)
        # Delivery removes the local film once Immich holds the copy; that run is done.
        if not output_path.is_file() and not _delivered_to_immich(matching_run):
            return "generated output file is missing"
        return matching_run, output_path

    def _shots_lost(self, attempt_id: str) -> str | None:
        """What an Immich outage cost the film this attempt gave up, as its run recorded it."""
        run = self.db.get_run_by_automation_attempt(attempt_id)
        lost = lost_shot_warnings(run.warnings) if run is not None else []
        return JOINER.join(lost) or None

    def _withdraw_filmless_run(self, run: RunMetadata) -> None:
        """A run with no film must not read as a completed film or burn the cooldown."""
        self.db.update_run_status(
            run.run_id, "cancelled", completed_at=run.completed_at or datetime.now(tz=UTC)
        )

    def _retain_child_output(self, attempt_id: str, stdout: Any, stderr: Any) -> None:
        """Keep one complete transcript per attempt, whatever ended the child."""
        retain_output(
            self.config.cache.cache_path,
            attempt_id,
            _coerce_process_output(stdout),
            _coerce_process_output(stderr),
            self._secrets(),
        )

    def _finish(
        self,
        attempt: AutomationAttempt,
        outcome: AutoOutcome,
        reason: str,
        *,
        candidate: MemoryCandidate | None = None,
        run_id: str | None = None,
        output_path: Path | None = None,
        error: str | None = None,
        action: AutoAction = AutoAction.GENERATION,
        lost_shots: tuple[str, ...] = (),
    ) -> AutoRunResult:
        """Persist one terminal transition and return the same public result."""
        candidate_category = None
        if candidate is not None:
            candidate_category = getattr(candidate.category, "value", str(candidate.category))
        self.state.finish_attempt(
            attempt.id,
            outcome,
            reason,
            candidate_category=candidate_category,
            memory_type=candidate.memory_type if candidate else None,
            memory_key=candidate.memory_key if candidate else None,
            run_id=run_id,
            error=error,
        )
        return AutoRunResult(
            outcome=outcome,
            reason=reason,
            action=action,
            candidate=candidate,
            run_id=run_id,
            output_path=output_path,
            error=error,
            lost_shots=lost_shots,
            recent_categories=self.last_recent_categories,
            rejections=tuple(
                AutoRejection(
                    category=item.candidate.category.value,
                    memory_key=item.candidate.memory_key,
                    rule=item.rule,
                )
                for item in self.last_variety_decision.rejected
            ),
        )

    def _preflight_error(self, result: Any) -> str | None:
        """Turn one Immich preflight result into a sanitized automation diagnostic."""
        from immich_memories.preflight import CheckStatus

        if result.status is not CheckStatus.ERROR:
            return None
        error = f"Immich preflight failed: {result.message}"
        if result.details:
            error = f"{error}: {result.details}"
        error = _safe_tail(error, self._secrets()) or "Immich preflight failed"
        self.last_suggest_status = SuggestStatus(
            outcome=SuggestOutcome.PREFLIGHT_FAILED,
            error=error,
        )
        logger.error("%s", error)
        return error

    def _check_immich_preflight(self) -> Any:
        """Run the one connection check shared by a retry and later discovery."""
        from immich_memories.preflight_immich import check_immich

        return check_immich(self.config, outage_watch=self._outage_watch)

    def _notify_generation_failure(self, candidate: MemoryCandidate, error: str) -> None:
        """Keep the parent responsible only when the child did not complete."""
        _send_notification(
            config=self.config,
            memory_type=candidate.memory_type,
            success=False,
            error=error,
        )

    def _fail_candidate(
        self,
        attempt: AutomationAttempt,
        reason: str,
        *,
        candidate: MemoryCandidate | None,
        error: object | _BoundedProcessDetails | None = None,
        notice: str | None = None,
    ) -> AutoRunResult:
        """Persist one safe parent failure, then notify exactly once best-effort.

        ``notice`` is a coded warning the notification words in the film's language.
        """
        if isinstance(error, _BoundedProcessDetails):
            safe_error = error.text
        else:
            safe_error = _safe_tail(error if error is not None else reason, self._secrets())
        safe_error = safe_error or reason
        result = self._finish(
            attempt,
            AutoOutcome.FAILED,
            reason,
            candidate=candidate,
            error=safe_error,
        )
        if candidate is not None:
            try:
                self._notify_generation_failure(candidate, notice or safe_error)
            except Exception as exc:
                logger.warning(
                    "Failure notification could not be delivered: %s",
                    _safe_tail(exc, self._secrets()) or exc.__class__.__name__,
                )
        return result

    def _candidates_for_attempt(
        self, attempt: AutomationAttempt, candidate_key: str | None = None
    ) -> tuple[list[MemoryCandidate], AutoRunResult | None]:
        """The candidates to try, best first, or the terminal result of candidate discovery."""
        candidates = self.suggest(
            limit=None if candidate_key is not None else MAX_CANDIDATES_PER_RUN
        )
        if candidate_key is not None:
            candidates = [c for c in candidates if c.memory_key == candidate_key]
        if self.last_suggest_status.outcome is SuggestOutcome.PREFLIGHT_FAILED:
            reason = "Immich preflight failed"
            result = self._finish(
                attempt,
                AutoOutcome.FAILED,
                reason,
                error=self.last_suggest_status.error or reason,
            )
            return [], result
        # Here and not in `suggest`, which `auto status` and the web page call read-only.
        remember_immich_answered(self.config)
        if not candidates and candidate_key is not None:
            reason = f"{STALE_CANDIDATE_REASON}: {candidate_key}. Run auto suggest again."
            return [], self._finish(attempt, AutoOutcome.FAILED, reason, error=reason)
        if not candidates:
            logger.info("No eligible candidates found")
            result = self._finish(attempt, AutoOutcome.SKIPPED, NO_ELIGIBLE_CANDIDATES)
            return [], result
        return candidates, None

    def retry_pending_delivery(
        self,
        attempt: AutomationAttempt,
        *,
        dry_run: bool,
    ) -> AutoRunResult | None:
        """Retry the oldest deliverable auto artifact, if one exists."""
        return self._pending_delivery_retry().run(
            attempt,
            dry_run=dry_run,
            pending=self._prepared_pending_delivery,
        )

    def _pending_delivery_leg(
        self,
        attempt: AutomationAttempt,
        *,
        dry_run: bool,
        candidate_key: str | None,
    ) -> AutoRunResult | None:
        """Run the queued-delivery leg, unless an explicit choice asked to generate.

        An explicit choice must not reach delivery telemetry: phase updates are
        forward-only, so a delivery phase written here would drop every phase the
        generation child later reports.
        """
        if candidate_key is not None:
            return None
        preflight_result = self._prepare_pending_delivery_retry(attempt)
        if preflight_result is not None:
            return preflight_result
        return self.retry_pending_delivery(attempt, dry_run=dry_run)

    def _pending_delivery_retry(self) -> PendingDeliveryRetry:
        """Bind this runner's durable collaborators to one retry state machine."""
        return PendingDeliveryRetry(
            self.config,
            self.db,
            self.state,
            lambda value: _safe_tail(value, self._secrets()),
            self.last_recent_categories,
        )

    def _prepare_pending_delivery_retry(
        self,
        attempt: AutomationAttempt,
    ) -> AutoRunResult | None:
        """Run retry preflight only after selecting an executable artifact."""
        pending = self.db.get_oldest_pending_delivery(source="auto")
        if pending is None or pending.output_path is None:
            return None
        if abandon_if_exhausted(pending, config=self.config, db=self.db):
            return None
        retry = self._pending_delivery_retry()
        retry.start_delivery(attempt)
        preflight = self._check_immich_preflight()
        preflight_error = self._preflight_error(preflight)
        if preflight_error is None:
            self._prepared_immich_preflight = preflight
            self._prepared_pending_delivery = pending
            return None
        return retry.finish(
            attempt,
            AutoOutcome.FAILED,
            "Immich preflight failed",
            run_id=pending.run_id,
            output_path=Path(pending.output_path),
            error=preflight_error,
        )

    def suggest(self, limit: int | None = DEFAULT_SUGGESTION_LIMIT) -> list[MemoryCandidate]:
        """Detect, score, and rank memory candidates from the Immich library."""
        self.last_variety_decision = VarietyDecision(eligible=[], rejected=[])
        self.last_backoff_skips: dict[str, str] = {}
        self.last_notes: tuple[str, ...] = ()
        self.last_recent_categories = ()
        self.last_suggest_status = SuggestStatus()
        immich_result = self._prepared_immich_preflight
        self._prepared_immich_preflight = None
        if immich_result is None:
            immich_result = self._check_immich_preflight()
        if self._preflight_error(immich_result) is not None:
            return []

        recent_auto_runs = self._recent_auto_runs()
        self.last_recent_categories = tuple(
            run.memory_category for run in recent_auto_runs if run.memory_category is not None
        )
        discovered = self._discovery.discover(
            limit=limit,
            recent_auto_runs=self._pacing_auto_runs(),
            outage_watch=self._outage_watch,
        )
        self.last_variety_decision = discovered.variety_decision
        self.last_backoff_skips = discovered.backoff_skips
        self.last_notes = discovered.notes
        return discovered.candidates

    def _lease(self) -> AutomationLease:
        return automation_lease(self.config)

    def settle_interrupted_attempts(self) -> list[AutomationAttempt]:
        """End attempts a dead process left running, unless a live one holds the lease.

        With nothing reading `running` it leaves the lease alone: the timer settles every 30
        seconds, and a trigger or `auto run` landing while it held the lease was refused.
        """
        if not self.state.has_running_attempt():
            return []
        lease = self._lease()
        try:
            lease.acquire()
        except AutomationAlreadyRunningError:
            return []
        try:
            return end_interrupted_attempts(self.config, self.state)
        finally:
            lease.release()

    def start_one(
        self, *, reason: str = "daily wake", dry_run: bool = False, forced: bool = False
    ) -> StartedAutoRun:
        """Take the automation lease and open the durable attempt that owns it.

        The caller must execute the returned handle — that is what releases the
        lease. `reason` becomes the attempt's history entry, so a triggered run
        is told apart from a nightly one everywhere automation is inspected; a
        dry run says so from its start, so it never stands in for the day's run. A
        `forced` attempt is a film somebody asked for: it paces nothing, so neither the
        cooldown nor the daily timer counts it.

        Raises:
            AutomationAlreadyRunningError: another process holds the lease.
        """
        lease = self._lease()
        lease.acquire()
        try:
            end_interrupted_attempts(self.config, self.state)
            attempt = self.state.start_attempt(
                reason=f"{reason}{DRY_RUN_MARK}" if dry_run else reason, forced=forced
            )
        except BaseException:
            lease.release()
            raise
        return StartedAutoRun(self, attempt, lease)

    def run_one(
        self,
        *,
        force: bool = False,
        cooldown_hours: int | None = None,
        upload: bool = False,
        dry_run: bool = False,
        candidate_key: str | None = None,
    ) -> AutoRunResult:
        """Run one durable automation decision and return its exact outcome."""
        try:
            started = self.start_one(dry_run=dry_run, forced=force)
        except AutomationAlreadyRunningError:
            return AutoRunResult(
                outcome=AutoOutcome.SKIPPED,
                reason=ALREADY_RUNNING,
            )
        return started.execute(
            force=force,
            cooldown_hours=cooldown_hours,
            upload=upload,
            dry_run=dry_run,
            candidate_key=candidate_key,
        )

    def _settle_process(
        self, attempt: AutomationAttempt, candidate: MemoryCandidate, process: ProcessResult
    ) -> AutoRunResult:
        """Turn a finished generation child into the attempt's one terminal result."""
        self._retain_child_output(attempt.id, process.stdout, process.stderr)

        if process.returncode != 0:
            reason = f"generation subprocess exited with code {process.returncode}"
            process_error = self._process_details(process.stdout, process.stderr)
            lost = self._shots_lost(attempt.id)
            if lost is not None:
                logger.error("Not kept: %s", render_warning(lost))
                return self._fail_candidate(
                    attempt, render_warning(lost), candidate=candidate, notice=lost
                )
            logger.error("%s: %s", reason, process_error.text)
            return self._fail_candidate(
                attempt,
                reason,
                candidate=candidate,
                error=process_error,
            )

        proven = self._proven_output(attempt.id, candidate, f"{process.stdout}\n{process.stderr}")
        if isinstance(proven, _Declined):
            logger.info("Declined: %s", proven.reason)
            return self._finish(attempt, AutoOutcome.SKIPPED, proven.reason, candidate=candidate)
        if isinstance(proven, str):
            return self._fail_candidate(attempt, proven, candidate=candidate, error=proven)
        matching_run, output_path = proven

        logger.info("Generation completed successfully: %s", output_path)
        return self._finish(
            attempt,
            AutoOutcome.COMPLETED,
            _generation_completion_reason(matching_run),
            candidate=candidate,
            run_id=matching_run.run_id,
            # A delivered film's local copy is gone; don't announce a path that isn't there.
            output_path=output_path if output_path.is_file() else None,
            lost_shots=tuple(lost_shot_warnings(matching_run.warnings)),
        )

    def _run_one_under_lease(
        self,
        attempt: AutomationAttempt,
        *,
        force: bool,
        cooldown_hours: int | None,
        upload: bool,
        dry_run: bool,
        candidate_key: str | None = None,
    ) -> AutoRunResult:
        """Execute and persist one automation decision while its lease is held."""
        candidate: MemoryCandidate | None = None

        try:
            self.state.record_discovery(attempt.id)
            if not dry_run:
                self._outage_watch = watch_for_start(self.config, self.state, attempt)
            delivery_result = self._pending_delivery_leg(
                attempt, dry_run=dry_run, candidate_key=candidate_key
            )
            if delivery_result is not None:
                return delivery_result

            effective_cooldown = resolve_cooldown_hours(
                cooldown_hours,
                self.config.automation.cooldown_hours,
            )
            if not force and is_within_cooldown(self.db, effective_cooldown):
                return self._finish(attempt, AutoOutcome.SKIPPED, COOLDOWN_ACTIVE)

            candidates, no_candidates = self._candidates_for_attempt(attempt, candidate_key)
            if no_candidates is not None:
                return no_candidates
            candidate = candidates[0]
            # A film somebody picked is made however short it comes out.
            command = partial(self._command, upload=upload, decline_thin=candidate_key is None)
            if dry_run:
                logger.info("Dry run — would execute: %s", " ".join(command(attempt, candidate)))
                return self._finish(
                    attempt,
                    AutoOutcome.DRY_RUN,
                    "dry run",
                    candidate=candidate,
                )
        except Exception as exc:
            return self._fail_unexpectedly(attempt, candidate, exc)
        finally:
            self._prepared_immich_preflight = None
            self._prepared_pending_delivery = None
            self._outage_watch = None
        return self._film_the_first_with_enough(attempt, candidates, command)

    def _command(
        self,
        attempt: AutomationAttempt,
        candidate: MemoryCandidate,
        *,
        upload: bool,
        decline_thin: bool,
    ) -> list[str]:
        return _build_generate_command(
            candidate,
            # One switch for manual and automatic films (automation's old pair maps onto it).
            upload or self.config.upload.enabled,
            automation_attempt_id=attempt.id,
            config_path=self.config_path,
            album_name=self.config.upload.album_name,
            decline_thin=decline_thin,
        )

    def _fail_unexpectedly(
        self, attempt: AutomationAttempt, candidate: MemoryCandidate | None, exc: Exception
    ) -> AutoRunResult:
        reason = "automation failed"
        error = _safe_tail(exc, self._secrets()) or exc.__class__.__name__
        logger.error("%s: %s", reason, error)
        return self._fail_candidate(attempt, reason, candidate=candidate, error=error)

    def _film_the_first_with_enough(
        self,
        attempt: AutomationAttempt,
        candidates: list[MemoryCandidate],
        command: Callable[[AutomationAttempt, MemoryCandidate], list[str]],
    ) -> AutoRunResult:
        """Film the best candidate, going on to the next while one holds too little.

        Each candidate gets an attempt of its own, so the history says which were passed over
        and why, each keeps its transcript, and each one declined sits out for a week.
        """
        passed_over: list[PassedOver] = []
        for candidate in candidates:
            if passed_over:
                attempt = self.state.start_attempt(reason=attempt.reason, forced=attempt.forced)
            result = self._film(attempt, candidate, command)
            if result.outcome is not AutoOutcome.SKIPPED:
                return replace(result, passed_over=tuple(passed_over))
            passed_over.append(
                PassedOver(candidate.category.value, candidate.memory_key, result.reason)
            )
            logger.info("Passed over %s: %s", backoff_label(candidate.memory_key), result.reason)
        if len(passed_over) > 1:
            reason = f"{DECLINED_REASON}: {len(passed_over)} candidates tried, each held too little"
            logger.info("No film: %s", reason)
            result = replace(result, reason=reason)
        return replace(result, passed_over=tuple(passed_over))

    def _film(
        self,
        attempt: AutomationAttempt,
        candidate: MemoryCandidate,
        command: Callable[[AutomationAttempt, MemoryCandidate], list[str]],
    ) -> AutoRunResult:
        """Run one candidate's generation child and settle its attempt."""
        try:
            cmd = command(attempt, candidate)
            logger.info("Generating: %s (score=%.3f)", candidate.reason, candidate.score)
            logger.info("Running: %s", " ".join(cmd))
            generation = otel.start(
                "automation.generate",
                {
                    "automation.attempt.id": attempt.id,
                    "memory.type": candidate.memory_type,
                    "memory.category": str(candidate.category),
                    "memory.assets": candidate.asset_count,
                    "memory.score": candidate.score,
                },
            )
            try:
                with (
                    otel.current(generation),
                    log_phase_progress(
                        lambda after: self.state.phase_events_after(attempt.id, after)
                    ),
                ):
                    process = self.execute(cmd)
                generation.set_attribute("process.exit.code", process.returncode)
            except subprocess.TimeoutExpired as exc:
                self._retain_child_output(attempt.id, exc.stdout, exc.stderr)
                details = self._process_details(exc.stdout, exc.stderr)
                timeout_error = _BoundedProcessDetails(
                    f"{_GENERATION_TIMEOUT_REASON}\n{details.text}"
                )
                logger.error(_GENERATION_TIMEOUT_REASON)
                otel.mark_failed(generation, "TimeoutExpired", _GENERATION_TIMEOUT_REASON)
                return self._fail_candidate(
                    attempt,
                    _GENERATION_TIMEOUT_REASON,
                    candidate=candidate,
                    error=timeout_error,
                )
            except Exception as exc:
                launch_error = _safe_tail(exc, self._secrets()) or "generation process failed"
                reason = "generation process could not be executed"
                logger.error("%s: %s", reason, launch_error)
                otel.mark_failed(generation, type(exc).__name__, reason)
                return self._fail_candidate(
                    attempt,
                    reason,
                    candidate=candidate,
                    error=launch_error,
                )
            finally:
                otel.end(generation)
            return self._settle_process(attempt, candidate, process)
        except Exception as exc:
            return self._fail_unexpectedly(attempt, candidate, exc)


def _delivered_to_immich(run: RunMetadata) -> bool:
    return run.delivery_status is DeliveryStatus.DELIVERED and bool(run.immich_asset_id)


def _generation_completion_reason(run: RunMetadata) -> str:
    if run.delivery_error:
        return "generation completed; " + run.delivery_error
    return "generation completed"
