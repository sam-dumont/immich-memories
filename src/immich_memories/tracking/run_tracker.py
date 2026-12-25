"""Run tracker for active pipeline runs."""

from __future__ import annotations

import contextlib
import logging
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from immich_memories import __version__
from immich_memories.operations.phases import PhaseEvent
from immich_memories.tracking.models import PhaseStats, RunMetadata
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.tracking.run_id import generate_run_id, save_with_redraw
from immich_memories.tracking.run_lifecycle_errors import DuplicateRunError
from immich_memories.tracking.system_info import capture_system_info

if TYPE_CHECKING:
    from immich_memories.db import Store
    from immich_memories.db.leases import Lease
    from immich_memories.processing.film_timeline import FilmTimeline, ShotTimes
    from immich_memories.processing.output_contract import OutputProbe
    from immich_memories.timeperiod import DateRange

logger = logging.getLogger(__name__)

# Redraws of a generated run id before a collision is reported; one is already rare.


class RunTracker:
    """Tracks a single pipeline run's progress and statistics."""

    def __init__(
        self,
        run_id: str | None = None,
        *,
        store: Store | None = None,
        capture_system: bool = True,
    ):
        """Initialize a run tracker.

        Args:
            run_id: Optional run ID. Generated if not provided.
            store: The store the run is recorded in; the configured one when omitted.
            capture_system: Whether to capture system info on start.
        """
        self.run_id = run_id or generate_run_id()
        # A generated id may be redrawn on a collision; one the caller chose never is.
        self._id_generated = run_id is None
        self.db = RunDatabase(store)
        self._capture_system = capture_system

        # Current state
        self._run: RunMetadata | None = None
        self._current_phase: str | None = None
        self._phase_start: datetime | None = None
        self._phase_start_time: float | None = None
        self._phase_llm_mark: object | None = None
        self._phase_items_total: int = 0
        self._lease: Lease | None = None

    def _require_started(self) -> RunMetadata:
        """Return the owned run or reject mutation by an unstarted tracker."""
        if self._run is None:
            raise RuntimeError("Run not started")
        return self._run

    def start_run(
        self,
        person_name: str | None = None,
        person_id: str | None = None,
        date_range: DateRange | None = None,
        person_names: tuple[str, ...] = (),
        target_duration_seconds: int = 600,
        memory_type: str | None = None,
        memory_key: str | None = None,
        memory_category: str | None = None,
        memory_people: tuple[str, ...] = (),
        source: str = "manual",
        automation_attempt_id: str | None = None,
    ) -> str:
        """Start tracking a new run.

        Args:
            person_name: Name of person (if filtering by person).
            person_names: Every person the run is about, the first included.
            person_id: ID of person (if filtering by person).
            date_range: Date range for the run.
            target_duration_seconds: Target video duration in seconds.
            memory_type: Memory preset type (year_in_review, trip, etc.).
            memory_key: Deterministic dedup fingerprint.
            memory_category: Detector category used for automation variety.
            memory_people: Person identities used for automation variety.
            source: How the run was triggered ("manual", "scheduled", "auto").
            automation_attempt_id: Durable parent automation attempt identity.

        Returns:
            The run ID.
        """
        run = RunMetadata(
            run_id=self.run_id,
            created_at=datetime.now(tz=UTC),
            status="running",
            memory_type=memory_type,
            memory_key=memory_key,
            memory_category=memory_category,
            memory_people=memory_people,
            source=source,
            automation_attempt_id=automation_attempt_id,
            person_name=person_name,
            person_names=person_names,
            person_id=person_id,
            date_range_start=date_range.start.date() if date_range else None,
            date_range_end=date_range.end.date() if date_range else None,
            target_duration_seconds=target_duration_seconds,
            app_version=__version__,
        )

        self._save_new_run(run)
        self._run = run
        if self._capture_system:
            self.record_system_info()
        from immich_memories.tracking.timing import active

        if collected := active():
            collected.run_id = self.run_id
        logger.info(f"Started run {self.run_id}")

        return self.run_id

    def record_system_info(self) -> None:
        """Capture diagnostics once, after the caller has connected to Immich."""
        run = self._require_started()
        if run.system_info is not None:
            return
        try:
            info = capture_system_info()
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            logger.warning("Failed to capture system info: %s", error)
            return
        if info is not None:
            run.system_info = info
            self.db.record_system_info(self.run_id, info.to_dict())

    def record_render_backend(self, backend: str) -> None:
        """Name the encoder a render worker used in place of this machine's own probe.

        A run with no diagnostics yet keeps none: the backend alone is not a system record.
        """
        run = self._require_started()
        if run.system_info is None or run.system_info.hw_accel_backend == backend:
            return
        run.system_info.hw_accel_backend = backend
        self.db.record_system_info(self.run_id, run.system_info.to_dict())

    def record_render_hardware(self, hardware: dict[str, str]) -> None:
        """Keep what the render asked for and what encoded the film, for `report` and `runs show`.

        A run with no diagnostics yet keeps none, as for the worker's backend.
        """
        run = self._require_started()
        if run.system_info is None:
            return
        run.system_info.render_hardware = hardware.copy()
        self.db.record_system_info(self.run_id, run.system_info.to_dict())

    def _save_new_run(self, run: RunMetadata) -> None:
        """Record the run under its lease, redrawing a generated id that is already taken.

        Taken means a row has it, or another start holds its lease on the way to writing one.

        A run id is its starting second plus 16 random bits, so two runs that start in the
        same second (the UI, the daily timer, a trigger) collide once in 65,536 starts.
        """

        def save(run_id: str) -> None:
            self.run_id = run.run_id = run_id
            try:
                # The lease comes first: a sweep that sees the row must also see its owner.
                self._hold_lease()
                self.db.save_run(run)
            except DuplicateRunError:
                # A refused tracker keeps no lease: it would shield nothing and block the id.
                self.release_run()
                raise

        save_with_redraw(save, self.run_id, generated=self._id_generated, draw=generate_run_id)

    def _hold_lease(self) -> None:
        from immich_memories.db.leases import LeaseHeldError

        try:
            lease = self.db.run_lease(self.run_id)
            lease.acquire()
        except LeaseHeldError:
            # Another start drew this id in the same second and holds it. Writing the row
            # anyway would leave it ownerless once that start gives the id up: the next sweep
            # would end this live run. The id is taken, like a row that already exists.
            raise DuplicateRunError(f"Run {self.run_id} is held by another process") from None
        except Exception as error:
            # A running row with no owner is swept as dead while this process is still working,
            # and the finished film's `complete` is then refused. Better not to start.
            raise RuntimeError(
                f"Run {self.run_id} could not take its liveness lease ({type(error).__name__}); "
                "check that the cache directory is writable and the database is reachable"
            ) from error
        self._lease = lease

    def release_run(self) -> None:
        """Let go of the run's liveness lease; safe to call more than once.

        Called once the run's row has a terminal status. A run that never gets here (the
        process died) loses the lease with its process, which is what marks it interrupted.
        """
        lease, self._lease = self._lease, None
        if lease is None:
            return
        try:
            lease.release()
        except Exception:  # WHY: the run already ended; a lease error must not undo that
            logger.warning("Run %s could not release its liveness lease", self.run_id)
        with contextlib.suppress(OSError):
            lease.lock_path.unlink(missing_ok=True)

    def start_phase(
        self,
        phase_name: str,
        total_items: int = 0,
    ) -> None:
        """Start tracking a phase.

        Args:
            phase_name: Name of the phase.
            total_items: Expected number of items to process.
        """
        self._require_started()
        # Complete previous phase if any
        if self._current_phase:
            self.complete_phase()

        self._current_phase = phase_name
        self._phase_start = datetime.now(tz=UTC)
        self._phase_start_time = time.time()
        self._phase_items_total = total_items
        self._phase_llm_mark = _llm_mark()

        logger.debug(f"Started phase: {phase_name} (total items: {total_items})")

    def complete_phase(
        self,
        items_processed: int | None = None,
        errors: list[dict[str, Any]] | None = None,
        extra_metrics: dict[str, Any] | None = None,
    ) -> None:
        """Complete the current phase.

        Args:
            items_processed: Number of items processed (defaults to total_items).
            errors: List of error dictionaries.
            extra_metrics: Additional phase-specific metrics.
        """
        self._require_started()
        if not self._current_phase or not self._phase_start:
            return

        now = datetime.now(tz=UTC)
        duration = time.time() - (self._phase_start_time or time.time())

        if items_processed is None:
            items_processed = self._phase_items_total

        stats = PhaseStats(
            phase_name=self._current_phase,
            started_at=self._phase_start,
            completed_at=now,
            duration_seconds=duration,
            items_processed=items_processed,
            items_total=self._phase_items_total,
            errors=errors or [],
            extra_metrics={**_llm_spend_since(self._phase_llm_mark), **(extra_metrics or {})},
        )

        try:
            self.db.save_phase_stats(self.run_id, stats)
        except (OSError, RuntimeError) as exc:
            logger.warning("Failed to save phase stats for '%s': %s", stats.phase_name, exc)

        logger.debug(
            f"Completed phase: {self._current_phase} "
            f"({items_processed}/{self._phase_items_total} items, {duration:.1f}s)"
        )

        # Reset phase state
        self._current_phase = None
        self._phase_start = None
        self._phase_start_time = None
        self._phase_items_total = 0
        self._phase_llm_mark = None

    def record_title_source(self, source: str) -> None:
        """Record which source produced the film's opening title."""
        run = self._require_started()
        run.title_source = source
        self.db.record_title_source(self.run_id, source)

    def record_film_timeline(self, timeline: FilmTimeline) -> None:
        """Record what the rendered film spent its seconds on, map extra included."""
        run = self._require_started()
        run.film_timeline = timeline.as_dict()
        self.db.record_film_timeline(self.run_id, run.film_timeline)

    def record_shot_times(self, times: ShotTimes) -> None:
        """Record when each shot of the rendered film plays; nothing when the render can't say."""
        run = self._require_started()
        if not times:
            return
        run.shot_times = {
            asset_id: (round(start, 3), round(held, 3)) for asset_id, (start, held) in times.items()
        }
        self.db.record_shot_times(self.run_id, run.shot_times)

    def record_phase_event(self, event: PhaseEvent) -> bool:
        """Record one public phase without letting stale telemetry move backwards."""
        self._require_started()
        try:
            updated = self.db.update_operational_phase(self.run_id, event)
        except (OSError, RuntimeError, SQLAlchemyError):
            logger.warning("Could not persist operational phase '%s'", event.phase.value)
            return False
        if updated and self._run is not None:
            self._run.last_phase = event.phase
            self._run.phase_events.append(event.to_dict())
        elif not updated:
            logger.warning("Ignored backward operational phase '%s'", event.phase.value)
        return updated

    def complete_run(
        self,
        output_path: Path | str | None = None,
        clips_analyzed: int = 0,
        clips_selected: int = 0,
        errors_count: int = 0,
    ) -> RunMetadata:
        """Finalize run with output info.

        Args:
            output_path: Path to output video.
            clips_analyzed: Total clips analyzed.
            clips_selected: Clips selected for output.
            errors_count: Total errors encountered.

        Returns:
            The completed RunMetadata.
        """
        self._require_started()
        # Complete any pending phase
        if self._current_phase:
            self.complete_phase()

        now = datetime.now(tz=UTC)

        # Get output file info
        output_size_bytes = 0
        output_duration_seconds = 0.0

        if output_path:
            output_path = Path(output_path)
            if output_path.exists():
                output_size_bytes = output_path.stat().st_size
                output_duration_seconds = self._get_video_duration(output_path)

        self.db.update_run_status(
            run_id=self.run_id,
            status="completed",
            completed_at=now,
            output_path=str(output_path) if output_path else None,
            output_size_bytes=output_size_bytes,
            output_duration_seconds=output_duration_seconds,
            clips_analyzed=clips_analyzed,
            clips_selected=clips_selected,
            errors_count=errors_count,
        )

        self.db.record_llm_metrics(self.run_id, _llm_run_total() or {})
        self.release_run()

        # Reload to get full data with phases
        run = self.db.get_run(self.run_id)
        if run:
            self._run = run

        logger.info(f"Completed run {self.run_id} (status: completed)")

        # Save metadata JSON alongside video
        if output_path and run:
            self._mirror_metadata_sidecar(run, Path(output_path).parent)

        return self._run or run  # type: ignore

    def complete_artifact(
        self,
        output_path: Path | str,
        probe: OutputProbe,
        warnings: list[str],
        *,
        delivery_requested: bool = False,
        delivery_album: str | None = None,
        clips_analyzed: int = 0,
        clips_selected: int = 0,
        errors_count: int = 0,
    ) -> RunMetadata:
        """Complete a validated local artifact without probing or attempting delivery."""
        self._require_started()
        if self._current_phase:
            self.complete_phase()

        output_path = Path(output_path)
        run = self.db.complete_artifact(
            run_id=self.run_id,
            completed_at=datetime.now(tz=UTC),
            output_path=str(output_path),
            output_size_bytes=probe.size_bytes,
            output_duration_seconds=probe.duration_seconds,
            delivery_requested=delivery_requested,
            delivery_album=delivery_album,
            warnings=warnings,
            clips_analyzed=clips_analyzed,
            clips_selected=clips_selected,
            errors_count=errors_count,
        )
        self._run = run
        self.release_run()
        self._mirror_metadata_sidecar(run, output_path.parent)
        logger.info("Completed artifact for run %s", self.run_id)
        return run

    def mark_delivery_pending(
        self,
        error: str,
        *,
        attempted: bool = True,
        asset_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> RunMetadata:
        """Record one failed Immich call and refresh durable metadata."""
        self._require_started()
        if asset_id or warnings:
            self.db.mark_delivery_pending(
                self.run_id,
                error,
                attempted=attempted,
                asset_id=asset_id,
                warnings=warnings,
            )
        else:
            self.db.mark_delivery_pending(self.run_id, error, attempted=attempted)
        return self._reload_and_refresh_sidecar()

    def mark_delivery_abandoned(
        self,
        error: str,
        *,
        asset_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> RunMetadata:
        """Keep the completed film when the configured key cannot finish delivery."""
        self._require_started()
        self.db.mark_delivery_abandoned(
            self.run_id,
            error,
            asset_id=asset_id,
            warnings=warnings,
        )
        return self._reload_and_refresh_sidecar()

    def mark_delivered(self, asset_id: str, *, warnings: list[str] | None = None) -> RunMetadata:
        """Record one successful Immich call and refresh durable metadata."""
        self._require_started()
        if warnings:
            self.db.mark_delivered(self.run_id, asset_id, warnings=warnings)
        else:
            self.db.mark_delivered(self.run_id, asset_id)
        return self._reload_and_refresh_sidecar()

    def _reload_and_refresh_sidecar(self) -> RunMetadata:
        """Reload the current run and mirror it beside its completed artifact."""
        run = self.db.get_run(self.run_id)
        if run is None:
            raise RuntimeError(f"Run disappeared from database: {self.run_id}")
        self._run = run
        self._mirror_metadata_sidecar(run)
        return run

    def _mirror_metadata_sidecar(
        self,
        run: RunMetadata,
        output_dir: Path | None = None,
    ) -> None:
        """Best-effort mirror of authoritative database state beside an artifact."""
        if output_dir is None:
            if not run.output_path:
                return
            output_dir = Path(run.output_path).parent
        try:
            self._save_metadata_json(output_dir, run)
        except Exception:  # WHY: a diagnostic mirror cannot change pipeline lifecycle
            logger.warning("Failed to refresh run metadata sidecar")

    def fail_run(self, error: str, errors_count: int = 1) -> None:
        """Mark run as failed.

        Args:
            error: Error message.
            errors_count: Total errors encountered.
        """
        self._require_started()
        run = self.db.get_run(self.run_id)
        if run is not None and run.status == "completed":
            logger.warning(
                "Run %s is already completed; preserving durable artifact state", self.run_id
            )
            self.release_run()
            return
        # Complete any pending phase
        if self._current_phase:
            self.complete_phase(errors=[{"error": error}])

        now = datetime.now(tz=UTC)

        self.db.update_run_status(
            run_id=self.run_id,
            status="failed",
            completed_at=now,
            errors_count=errors_count,
        )
        # A run that burned four minutes on the model and then fell over is
        # exactly the one worth being able to see afterwards.
        self.db.record_llm_metrics(self.run_id, _llm_run_total() or {})
        self.release_run()

        logger.error(f"Run {self.run_id} failed: {error}")

    def cancel_run(self) -> None:
        """Mark run as cancelled."""
        self._require_started()
        if self._current_phase:
            self.complete_phase()

        now = datetime.now(tz=UTC)

        self.db.update_run_status(
            run_id=self.run_id,
            status="cancelled",
            completed_at=now,
        )
        self.release_run()

        logger.info(f"Run {self.run_id} cancelled")

    def _get_video_duration(self, path: Path) -> float:
        """The rendered film's duration in seconds, or 0.0 when ffprobe will not say."""
        from immich_memories.processing.clip_probing import probe_format_duration

        return probe_format_duration(path)

    def _save_metadata_json(self, output_dir: Path, run: RunMetadata) -> None:
        """Save run_metadata.json alongside output video.

        Args:
            output_dir: Directory to save to.
            run: The run metadata.
        """
        try:
            metadata_path = output_dir / "run_metadata.json"
            metadata_path.write_text(run.to_json())
            logger.debug(f"Saved run metadata to {metadata_path}")
        except (OSError, ValueError):
            logger.warning("Failed to refresh run metadata sidecar")

    @property
    def current_run(self) -> RunMetadata | None:
        """Get the current run metadata."""
        return self._run


def format_duration(seconds: float) -> str:
    """Format duration in human-readable form.

    Args:
        seconds: Duration in seconds.

    Returns:
        Formatted string like "12m 34s" or "1h 23m".
    """
    if seconds < 60:
        return f"{seconds:.0f}s"
    elif seconds < 3600:
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{minutes}m {secs:02d}s"
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f"{hours}h {minutes:02d}m"


def _llm_mark():
    """What the run had spent on the model when this phase began."""
    from immich_memories.analysis.llm import metrics as llm_metrics

    counters = llm_metrics.active()
    return counters.snapshot() if counters else None


def _llm_spend_since(mark) -> dict:
    """This phase's own share of the model budget, or nothing when unmeasured.

    Imported inside the call rather than at module scope: `analysis` is the
    heavier package and tracking is used by callers that never touch it.
    """
    from immich_memories.analysis.llm import metrics as llm_metrics

    counters = llm_metrics.active()
    if counters is None or mark is None:
        return {}
    return counters.since(mark).as_metrics()


def _llm_run_total() -> dict | None:
    """Everything the run spent on the model, whether or not a phase held it.

    Recorded on the failure paths too: a run that burned four minutes on the
    model and then fell over is exactly the one worth being able to see.

    `None` when nothing was collecting, so an unmeasured run is left alone
    rather than stamped with an empty record.
    """
    from immich_memories.analysis.llm import metrics as llm_metrics

    counters = llm_metrics.active()
    return counters.as_metrics() if counters is not None else None
