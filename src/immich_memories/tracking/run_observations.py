"""Run ownership begins before discovery, so failed cuts and preparation have history."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from functools import wraps
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from immich_memories import process_start
from immich_memories.analysis.llm import metrics as llm_metrics
from immich_memories.db import Store, open_store
from immich_memories.logging_config import set_current_run_id
from immich_memories.operational_warnings import merged_warnings
from immich_memories.operations.cancellation import PipelineCancelled
from immich_memories.storage_errors import storage_failure_message
from immich_memories.tracking import otel, timing
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.report_privacy import without_addresses_and_ids
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.tracking.run_tracker import RunTracker
from immich_memories.tracking.span_store import SpanStore

_tracker: ContextVar[RunTracker | None] = ContextVar("observed_run", default=None)


@contextmanager
def _saving_outcome() -> Iterator[None]:
    # Reporting a failure must not replace it with a second failed disk/database write.
    original = sys.exception()
    try:
        yield
    except (OSError, SQLAlchemyError) as error:
        if original is None or (isinstance(original, SystemExit) and timing.clean_exit(original)):
            raise
        logging.getLogger(__name__).warning(
            "Could not save run status or diagnostics. %s",
            storage_failure_message(error) or "Check storage permissions and free space.",
        )


def current_tracker() -> RunTracker | None:
    """Let render reuse the run that already paid for discovery and selection."""
    return _tracker.get()


def record_connected_system() -> None:
    """Attach hardware diagnostics to an observed run after Immich answers."""
    if tracker := current_tracker():
        tracker.record_system_info()


@contextmanager
def observe_run(
    store: Store,
    *,
    source: str,
    memory_type: str | None = None,
    capture_system: bool = True,
    startup: process_start.Startup | None = None,
) -> Iterator[RunTracker]:
    """Save buffered work on success, cancellation, or failure, then reset context.

    `startup` is when the process began on the run's clock and where its phases ended; the
    time from it to here is recorded as a `startup` span so a run accounts for its imports,
    config and system probe.
    """
    tracker = RunTracker(store=store, capture_system=capture_system)
    tracker.start_run(source=source, memory_type=memory_type)
    token = _tracker.set(tracker)
    # Every line from discovery on carries the run id, not just the render phase.
    set_current_run_id(tracker.run_id)
    run_span = _open_run_span(tracker.run_id, source, memory_type, startup)
    with (
        ExitStack() as cleanup,
        otel.current(run_span),
        timing.collecting() as collected,
        llm_metrics.collecting() as counters,
    ):
        cleanup.callback(otel.end, run_span)
        cleanup.callback(_tracker.reset, token)
        cleanup.callback(set_current_run_id, None)
        cleanup.callback(tracker.release_run)
        _remember_trace(collected)
        try:
            with timing.span("run", traced=False) as root:
                timing.open_at(root, startup)
                yield tracker
        except (PipelineCancelled, KeyboardInterrupt):
            with _saving_outcome():
                if _still_running(tracker):
                    tracker.cancel_run()
            raise
        except SystemExit as error:
            with _saving_outcome():
                if _still_running(tracker):
                    _end_on_exit(tracker, error)
            raise
        except BaseException as error:
            otel.record_error(run_span, timing.describe_error(error))
            with _saving_outcome():
                tracker.fail_run(storage_failure_message(error) or str(error))
            raise
        else:
            if _still_running(tracker):
                tracker.complete_run()
        finally:
            with _saving_outcome():
                _save_observations(tracker.db, tracker.run_id, collected, counters, run_span)


def _open_run_span(
    run_id: str, source: str, memory_type: str | None, startup: process_start.Startup | None
) -> otel.Span:
    # The trace's root opens where the process began; it closes once the outcome is saved.
    return otel.start(
        "run",
        {"run.id": run_id, "run.source": source, "run.memory_type": memory_type},
        at=otel.wall(startup.started) if startup is not None else None,
    )


def _remember_trace(collected: timing.Collector) -> None:
    # Saved with the run, so its report can name the trace to open.
    if trace_id := otel.current_trace_id():
        collected.diagnostics["trace_id"] = trace_id


def _still_running(tracker: RunTracker) -> bool:
    saved = tracker.db.get_run(tracker.run_id)
    return saved is not None and saved.status == "running"


def _end_on_exit(tracker: RunTracker, error: SystemExit) -> None:
    # "Nothing worth a film" exits 0 after finishing the run's work.
    if timing.clean_exit(error):
        tracker.complete_run()
    else:
        tracker.fail_run(f"Exited with status {error.code}")


@contextmanager
def observe_render(config) -> Iterator[None]:
    """Collect around a direct render without taking ownership of its run lifecycle.

    The generator validates inputs before starting its run. A CLI-owned run already
    has a buffer; a direct render binds this buffer when RunTracker starts it.
    """
    if timing.active() is not None:
        yield
        return
    from immich_memories.tracking.report_context import record_config

    run_span = otel.start("run")
    with (
        otel.current(run_span),
        timing.collecting() as collected,
        llm_metrics.collecting() as counters,
    ):
        record_config(config, {})
        try:
            with timing.span("run", traced=False):
                yield
        except BaseException as error:
            if not timing.clean_exit(error):
                otel.record_error(run_span, timing.describe_error(error))
            raise
        finally:
            if collected.run_id is not None:
                with _saving_outcome():
                    _save_observations(
                        RunDatabase(open_store(config)),
                        collected.run_id,
                        collected,
                        counters,
                        run_span,
                    )
            otel.end(run_span)


def _save_observations(
    database: RunDatabase,
    run_id: str,
    collected: timing.Collector,
    counters: llm_metrics.LLMCounters,
    run_span: otel.Span | None = None,
) -> None:
    saved = database.get_run(run_id)
    if saved is None:
        return
    warnings = [
        without_addresses_and_ids(warning, collected.hosts)
        for measured in collected.spans
        for warning in measured.warnings
        if warning not in collected.tried_again
    ]
    database.update_run_status(
        run_id, saved.status, warnings=merged_warnings(list(saved.warnings), warnings)
    )
    database.record_llm_metrics(run_id, counters.as_metrics())
    llm = {
        **{key.removeprefix("llm_"): value for key, value in counters.as_metrics().items()},
        "by_model": {name: asdict(spend) for name, spend in counters.by_model.items()},
        "by_stage": {name: asdict(spend) for name, spend in counters.by_stage.items()},
    }
    SpanStore(database.store).save(
        run_id,
        collected,
        **collected.diagnostics,
        private_terms=sorted(collected.private_terms),
        private_ids=sorted(collected.private_ids),
        llm=llm,
    )
    _export_timings(database.store, run_id, collected)
    if run_span is not None:
        # Read back: the outcome above is the one saved, so the trace and `runs show` agree.
        final = database.get_run(run_id) or saved
        otel.finish_run(
            run_span,
            run_id=run_id,
            status=final.status,
            source=final.source,
            llm=llm,
            film=_film(final),
        )


def _film(run: RunMetadata) -> dict[str, Any]:
    """What the run made, for its trace. Names, albums and asset ids stay in the store."""
    span_days = (
        (run.date_range_end - run.date_range_start).days + 1
        if run.date_range_start and run.date_range_end
        else None
    )
    return {
        "memory.type": run.memory_type,
        "memory.category": run.memory_category,
        "memory.span_days": span_days,
        "film.target_seconds": run.target_duration_seconds,
        "film.duration_seconds": run.output_duration_seconds or None,
        "film.size_bytes": run.output_size_bytes or None,
        "film.clips.analyzed": run.clips_analyzed,
        "film.clips.selected": run.clips_selected,
        "film.title_source": run.title_source,
        "film.delivery": str(run.delivery_status),
        "film.delivery.attempts": run.delivery_attempts or None,
        "run.errors": run.errors_count or None,
    }


def _export_timings(store: Store, run_id: str, collected: timing.Collector) -> None:
    import json
    import logging

    from immich_memories.operations.run_index import attempt_dir_for_run
    from immich_memories.security import write_secret_file

    attempt = attempt_dir_for_run(run_id, store=store)
    if attempt is None:
        return
    try:
        write_secret_file(
            attempt / "timings.private.json",
            json.dumps(
                [span.to_dict() for span in sorted(collected.spans, key=lambda item: item.span_id)]
            ),
        )
        # Files a stage asked to keep beside the run's outputs (the free-text trace).
        for name, text in collected.diagnostics.get("attempt_files", {}).items():
            write_secret_file(attempt / name, text)
    except OSError:
        logging.getLogger(__name__).warning("Could not mirror timings into the attempt directory")


def observed_command(source: str, *, capture_system: bool = True):
    """Wrap a Click command after its context has resolved the configured store."""

    def decorate(command):
        @wraps(command)
        def observed(ctx, *args, **kwargs):
            if current_tracker() is not None or kwargs.get("dry_run"):
                return command(ctx, *args, **kwargs)
            store = open_store(ctx.obj["config"])
            process_start.mark("store")
            with observe_run(
                store,
                source=kwargs.get("source") or source,
                memory_type=kwargs.get("memory_type"),
                startup=process_start.claim(),
                capture_system=capture_system,
            ):
                from immich_memories.tracking.report_context import record_config

                record_config(ctx.obj["config"], kwargs)
                return command(ctx, *args, **kwargs)

        return observed

    return decorate
