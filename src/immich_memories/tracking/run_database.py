"""Pipeline run history, kept in the store.

Row conversion lives in run_database_rows.py; the lifecycle transition errors in
run_lifecycle_errors.py. Every lifecycle transition is one conditional UPDATE, so two
processes racing on the same run cannot both win it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from immich_memories.db import Store, now_db, open_store, to_db
from immich_memories.db.leases import Lease
from immich_memories.db.tables import (
    album_runs,
    attempt_phase_events,
    automation_attempts,
    phase_stats,
    pipeline_runs,
    run_phase_events,
)
from immich_memories.operations.phases import PhaseEvent
from immich_memories.security import private_temp_dir
from immich_memories.tracking.models import DeliveryStatus, PhaseStats, RunMetadata
from immich_memories.tracking.phase_rows import advance_phase, read_phase_events
from immich_memories.tracking.run_database_rows import (
    phase_stats_to_row,
    row_to_phase_stats,
    row_to_run,
    run_to_row,
)
from immich_memories.tracking.run_lifecycle_errors import (
    DuplicateRunError,
    raise_invalid_artifact_transition,
    raise_invalid_delivery_transition,
)

logger = logging.getLogger(__name__)

# SQLite's default limit on bound variables is 999; stay under it for `IN (...)`.
_CHUNK = 900

_RUNS = pipeline_runs.c
_ALBUM_RUNS = album_runs.c
_COMPLETION_ORDER = (
    sa.func.coalesce(_RUNS.completed_at, _RUNS.created_at).desc(),
    _RUNS.created_at.desc(),
    _RUNS.run_id.desc(),
)


def _chunks(values: Sequence[str]) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


# What a run list shows: every column but the host diagnostics blob and the legacy event array.
_SUMMARY_COLUMNS = [c for c in pipeline_runs.c if c.name not in ("system_info", "phase_events")]


class RunDatabase:
    """Pipeline run history: every run, its phase timings, and its delivery lifecycle."""

    def __init__(self, store: Store | None = None):
        self.store = store or open_store()

    def save_run(self, run: RunMetadata) -> None:
        """Insert a new run without replacing an existing authoritative identity."""
        try:
            with self.store.begin() as conn:
                conn.execute(sa.insert(pipeline_runs), [run_to_row(run)])
                if run.phase_events:
                    conn.execute(
                        sa.insert(run_phase_events),
                        [{"run_id": run.run_id, "event": event} for event in run.phase_events],
                    )
        except IntegrityError as error:
            raise DuplicateRunError(f"Pipeline run already exists: {run.run_id}") from error

    def record_system_info(self, run_id: str, system_info: dict) -> None:
        """Attach diagnostics after a run has connected to its library."""
        with self.store.begin() as conn:
            conn.execute(
                sa.update(pipeline_runs)
                .where(_RUNS.run_id == run_id)
                .values(system_info=system_info)
            )

    def update_operational_phase(self, run_id: str, event: PhaseEvent) -> bool:
        """Persist a monotonic run phase and mirror its exact automation attempt."""
        with self.store.begin() as conn:
            advanced = advance_phase(
                conn, pipeline_runs, _RUNS.run_id, run_id, event, run_phase_events.c.run_id
            )
            if advanced is None:
                raise KeyError(f"Unknown pipeline run: {run_id}")
            if not advanced:
                return False
            attempt_id = conn.execute(
                sa.select(_RUNS.automation_attempt_id).where(_RUNS.run_id == run_id)
            ).scalar()
            if attempt_id:
                advance_phase(
                    conn,
                    automation_attempts,
                    automation_attempts.c.id,
                    attempt_id,
                    event,
                    attempt_phase_events.c.attempt_id,
                )
        return True

    def save_phase_stats(self, run_id: str, stats: PhaseStats) -> None:
        """Save phase timing statistics.

        A run that no longer exists (deleted mid-run) loses its phase stats with a
        warning: they are observability data, and losing them is acceptable.
        """
        try:
            with self.store.begin() as conn:
                conn.execute(sa.insert(phase_stats), [phase_stats_to_row(run_id, stats)])
        except IntegrityError:
            logger.warning(
                "Phase stats lost for '%s' — run_id '%s' may no longer exist in database",
                stats.phase_name,
                run_id,
            )

    def get_run(self, run_id: str) -> RunMetadata | None:
        """Get a single run by ID, with its phase timings."""
        runs = self._select_runs(
            sa.select(pipeline_runs).where(_RUNS.run_id == run_id), with_events=True
        )
        return runs[0] if runs else None

    def phase_events_after(self, run_id: str, after: int = 0) -> list[tuple[int, dict]]:
        """The run's phase events past event id `after`, as `(id, event)`, oldest first."""
        with self.store.connect() as conn:
            return read_phase_events(conn, run_phase_events.c.run_id, run_id, after)

    def describe_run(self, run: RunMetadata) -> None:
        """Fill resolved inputs on the run opened before discovery, preserving its lifecycle."""
        row = run_to_row(run)
        names = (
            "person_name",
            "person_names",
            "person_id",
            "date_range_start",
            "date_range_end",
            "target_duration_seconds",
            "memory_type",
            "memory_key",
            "memory_category",
            "memory_people",
            "source",
            "automation_attempt_id",
        )
        with self.store.begin() as conn:
            conn.execute(
                sa.update(pipeline_runs)
                .where(_RUNS.run_id == run.run_id)
                .values({name: row[name] for name in names})
            )

    def delete_run(self, run_id: str) -> bool:
        """Delete a run, its stats, and any album it built."""
        with self.store.begin() as session:
            result = session.execute(sa.delete(pipeline_runs).where(_RUNS.run_id == run_id))
            session.execute(sa.delete(album_runs).where(_ALBUM_RUNS.run_id == run_id))
        return result.rowcount > 0

    def record_album_run(
        self,
        *,
        run_id: str,
        album_name: str,
        album_id: str | None,
        asset_ids: Iterable[str],
        memory_key: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """Record the album a selection-only run built and the assets its cut chose.

        Deleting the run removes the row, so the exclusion is permanent for the life of the
        run and nothing more.
        """
        ids = [str(asset_id) for asset_id in asset_ids]
        with self.store.begin() as session:
            session.execute(sa.delete(album_runs).where(_ALBUM_RUNS.run_id == run_id))
            if ids:
                session.execute(
                    sa.insert(album_runs),
                    {
                        "run_id": run_id,
                        "album_name": album_name,
                        "album_id": album_id,
                        "asset_ids": ids,
                        "memory_key": memory_key,
                        "created_at": to_db(created_at or now_db()),
                    },
                )

    def album_run_asset_ids(self) -> frozenset[str]:
        """Every asset id a selection-only run chose for an album.

        Future selections read this and pass it as `owner_excluded_asset_ids`, so the same
        pictures are never picked for two different albums.
        """
        with self.store.connect() as session:
            rows = list(session.execute(sa.select(_ALBUM_RUNS.asset_ids)).scalars())
        assets: set[str] = set()
        for row in rows:
            if isinstance(row, list):
                assets.update(str(asset_id) for asset_id in row)
            elif isinstance(row, str):
                # defensive: the store always writes a list, never a bare string
                assets.add(row)
        return frozenset(assets)

    def album_run_for_run(self, run_id: str) -> dict | None:
        """One run's album-run record, for the CLI to report or re-use."""
        query = sa.select(album_runs).where(_ALBUM_RUNS.run_id == run_id)
        with self.store.connect() as session:
            row = session.execute(query).mappings().first()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "album_name": row["album_name"],
            "album_id": row["album_id"],
            "asset_ids": list(row["asset_ids"] or []),
            "memory_key": row["memory_key"],
            "created_at": row["created_at"],
        }

    def delete_album_run(self, run_id: str) -> bool:
        """Drop the album row for one run; the run record stays."""
        with self.store.begin() as session:
            result = session.execute(sa.delete(album_runs).where(_ALBUM_RUNS.run_id == run_id))
        return result.rowcount > 0

    def update_run_status(
        self,
        run_id: str,
        status: str,
        completed_at: datetime | None = None,
        output_path: str | None = None,
        output_size_bytes: int | None = None,
        output_duration_seconds: float | None = None,
        clips_analyzed: int | None = None,
        clips_selected: int | None = None,
        errors_count: int | None = None,
        delivery_album: str | None = None,
        warnings: list[str] | None = None,
    ) -> None:
        """Update run status and whichever other fields were given."""
        given = {
            "completed_at": to_db(completed_at),
            "output_path": output_path,
            "output_size_bytes": output_size_bytes,
            "output_duration_seconds": output_duration_seconds,
            "clips_analyzed": clips_analyzed,
            "clips_selected": clips_selected,
            "errors_count": errors_count,
            "delivery_album": delivery_album,
            "warnings": warnings,
        }
        values = {"status": status} | {k: v for k, v in given.items() if v is not None}
        with self.store.begin() as conn:
            conn.execute(sa.update(pipeline_runs).where(_RUNS.run_id == run_id).values(values))

    def run_lease(self, run_id: str) -> Lease:
        """The lease a run's owning process holds while the run is `running`.

        The operating system or the server drops it when that process dies, which is how
        `interrupt_orphaned_runs` tells a dead run from a slow one.
        """
        database = self.store.location.sqlite_path
        # A PostgreSQL lease never touches the file; an in-memory SQLite store has no directory.
        directory = database.parent / "run-leases" if database else private_temp_dir("run-leases")
        return Lease(f"run:{run_id}", directory / f"{run_id}.lock", self.store)

    def running_run_ids(self) -> list[str]:
        """Every run still recorded `running`, oldest first."""
        with self.store.connect() as conn:
            return list(
                conn.execute(
                    sa.select(_RUNS.run_id)
                    .where(_RUNS.status == "running")
                    .order_by(_RUNS.created_at)
                ).scalars()
            )

    def interrupt_runs(self, run_ids: Sequence[str], completed_at: datetime) -> list[str]:
        """End these runs as `interrupted` if they still read `running`; the ids it ended."""
        if not run_ids:
            return []
        with self.store.begin() as conn:
            still: set[str] = set(
                conn.execute(
                    sa.select(_RUNS.run_id).where(
                        _RUNS.run_id.in_(run_ids), _RUNS.status == "running"
                    )
                ).scalars()
            )
            conn.execute(
                sa.update(pipeline_runs)
                .where(_RUNS.run_id.in_(still), _RUNS.status == "running")
                .values(status="interrupted", completed_at=to_db(completed_at))
            )
        return [run_id for run_id in run_ids if run_id in still]

    def _transition(
        self,
        run_id: str,
        where: Sequence[sa.ColumnElement[bool]],
        values: dict[str, Any],
        refuse: Callable[[Connection, str], NoReturn],
    ) -> RunMetadata:
        """Apply one guarded lifecycle UPDATE, or name the precondition it missed."""
        with self.store.begin() as conn:
            result = conn.execute(
                sa.update(pipeline_runs).where(_RUNS.run_id == run_id, *where).values(values)
            )
            if result.rowcount != 1:
                refuse(conn, run_id)
        saved = self.get_run(run_id)
        if saved is None:  # pragma: no cover - the UPDATE just matched this row
            raise KeyError(f"Unknown pipeline run: {run_id}")
        return saved

    def mark_delivery_abandoned(
        self,
        run_id: str,
        error: str,
        *,
        asset_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> RunMetadata:
        """Stop retrying a delivery that has used up its attempts.

        The artifact stays completed and on disk; only its delivery gives up.
        Leaving it pending would consume every nightly wake forever, because the
        runner retries a pending delivery before it considers generating.
        """
        values: dict[str, Any] = {
            "delivery_status": DeliveryStatus.ABANDONED.value,
            "delivery_error": error,
        }
        if asset_id is not None:
            values["immich_asset_id"] = asset_id
        if warnings is not None:
            existing = self.get_run(run_id)
            values["warnings"] = (existing.warnings if existing else []) + warnings
        return self._transition(
            run_id,
            [_RUNS.status == "completed"],
            values,
            raise_invalid_delivery_transition,
        )

    def mark_delivery_pending(
        self,
        run_id: str,
        error: str,
        *,
        attempted: bool = True,
        asset_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> RunMetadata:
        """Record one failed delivery call without changing artifact completion."""
        values: dict[str, Any] = {
            "delivery_status": DeliveryStatus.PENDING.value,
            "delivery_attempts": _RUNS.delivery_attempts + int(attempted),
            "delivery_error": error,
            "immich_asset_id": asset_id,
        }
        if warnings:
            existing = self.get_run(run_id)
            values["warnings"] = (existing.warnings if existing else []) + warnings
        return self._transition(
            run_id,
            [_RUNS.status == "completed"],
            values,
            raise_invalid_delivery_transition,
        )

    def complete_artifact(
        self,
        run_id: str,
        *,
        completed_at: datetime,
        output_path: str,
        output_size_bytes: int,
        output_duration_seconds: float,
        delivery_requested: bool,
        delivery_album: str | None,
        warnings: list[str],
        clips_analyzed: int,
        clips_selected: int,
        errors_count: int,
        llm_metrics: dict | None = None,
    ) -> RunMetadata:
        """Atomically commit artifact facts and its initial delivery lifecycle."""
        delivery_status = (
            DeliveryStatus.PENDING if delivery_requested else DeliveryStatus.NOT_REQUESTED
        )
        return self._transition(
            run_id,
            [_RUNS.status == "running"],
            {
                "status": "completed",
                "completed_at": to_db(completed_at),
                "output_path": output_path,
                "output_size_bytes": output_size_bytes,
                "output_duration_seconds": output_duration_seconds,
                "clips_analyzed": clips_analyzed,
                "clips_selected": clips_selected,
                "errors_count": errors_count,
                "delivery_status": delivery_status.value,
                "delivery_attempts": 0,
                "delivery_error": None,
                "immich_asset_id": None,
                "delivery_album": delivery_album,
                "warnings": warnings.copy(),
                "llm_metrics": llm_metrics or None,
            },
            raise_invalid_artifact_transition,
        )

    def mark_delivered(
        self,
        run_id: str,
        asset_id: str,
        *,
        warnings: list[str] | None = None,
    ) -> RunMetadata:
        """Record one successful delivery call without changing artifact completion."""
        normalized_asset_id = asset_id.strip()
        if not normalized_asset_id:
            raise ValueError("Immich delivery requires a nonempty asset ID")
        values: dict[str, Any] = {
            "delivery_status": DeliveryStatus.DELIVERED.value,
            "delivery_attempts": _RUNS.delivery_attempts + 1,
            "delivery_error": None,
            "immich_asset_id": normalized_asset_id,
        }
        if warnings:
            existing = self.get_run(run_id)
            values["warnings"] = (existing.warnings if existing else []) + warnings
        return self._transition(
            run_id,
            [_RUNS.status == "completed", _RUNS.delivery_status == DeliveryStatus.PENDING.value],
            values,
            raise_invalid_delivery_transition,
        )

    def mark_uploaded_later(
        self, run_id: str, asset_id: str, *, album: str | None = None
    ) -> RunMetadata:
        """Record an upload someone asked for after the run finished.

        `mark_delivered` only follows a delivery the run asked for; this one is
        for a film that was kept local, or whose delivery gave up.
        """
        normalized_asset_id = asset_id.strip()
        if not normalized_asset_id:
            raise ValueError("Immich delivery requires a nonempty asset ID")
        return self._transition(
            run_id,
            [_RUNS.status == "completed"],
            {
                "delivery_status": DeliveryStatus.DELIVERED.value,
                "delivery_attempts": _RUNS.delivery_attempts + 1,
                "delivery_error": None,
                "immich_asset_id": normalized_asset_id,
                "delivery_album": album,
            },
            raise_invalid_delivery_transition,
        )

    def _pending_deliveries(self, source: str) -> sa.Select:
        return sa.select(_RUNS.run_id, _RUNS.output_path).where(
            _RUNS.status == "completed",
            _RUNS.delivery_status == DeliveryStatus.PENDING.value,
            _RUNS.output_path.is_not(None),
            _RUNS.source == source,
        )

    def get_oldest_pending_delivery(self, source: str) -> RunMetadata | None:
        """Return the oldest completed pending delivery for one source."""
        query = self._pending_deliveries(source).order_by(
            sa.func.coalesce(_RUNS.completed_at, _RUNS.created_at),
            _RUNS.created_at,
            _RUNS.run_id,
        )
        with self.store.connect() as conn:
            rows = conn.execute(query).all()
        for row in rows:
            if Path(row.output_path).is_file():
                return self.get_run(row.run_id)
            logger.warning(
                "Pending delivery run '%s' cannot be retried because its output file "
                "is missing or not a regular file: %s",
                row.run_id,
                row.output_path,
            )
        return None

    def count_pending_deliveries(self, source: str = "auto") -> int:
        """Count durable pending deliveries without hiding missing artifacts."""
        query = sa.select(sa.func.count()).select_from(self._pending_deliveries(source).subquery())
        with self.store.connect() as conn:
            return int(conn.execute(query).scalar_one())

    def record_llm_metrics(self, run_id: str, metrics: dict) -> None:
        """Store what the run spent on the model."""
        if not metrics:
            return
        self._set(run_id, llm_metrics=metrics.copy())

    def record_title_source(self, run_id: str, source: str) -> None:
        """Store which source produced the run's opening title."""
        self._set(run_id, title_source=source)

    def record_film_timeline(self, run_id: str, timeline: dict[str, float]) -> None:
        """Store the rendered film's content, title and map-extra seconds."""
        self._set(run_id, film_timeline=timeline.copy())

    def _set(self, run_id: str, **values: Any) -> None:
        with self.store.begin() as conn:
            conn.execute(sa.update(pipeline_runs).where(_RUNS.run_id == run_id).values(values))

    def _phases_of(self, run_ids: Sequence[str]) -> dict[str, list[PhaseStats]]:
        found: dict[str, list[PhaseStats]] = {}
        with self.store.connect() as conn:
            for chunk in _chunks(run_ids):
                rows = conn.execute(
                    sa.select(phase_stats)
                    .where(phase_stats.c.run_id.in_(chunk))
                    .order_by(phase_stats.c.started_at, phase_stats.c.id)
                ).mappings()
                for row in rows:
                    found.setdefault(row["run_id"], []).append(row_to_phase_stats(row))
        return found

    @staticmethod
    def _events_of(conn: sa.Connection, run_ids: Sequence[str]) -> dict[str, list[dict]]:
        found: dict[str, list[dict]] = {}
        table = run_phase_events
        for start in range(0, len(run_ids), 500):
            chunk = run_ids[start : start + 500]
            query = (
                sa.select(table.c.run_id, table.c.event)
                .where(table.c.run_id.in_(chunk))
                .order_by(table.c.id)
            )
            for row in conn.execute(query):
                found.setdefault(row.run_id, []).append(row.event)
        return found

    def _select_runs(
        self, query: sa.Select, *, with_phases: bool = True, with_events: bool = True
    ) -> list[RunMetadata]:
        """The runs `query` selects, with their phase events unless `with_events` is off.

        The events of all the runs come in one query per chunk, so a page costs a fixed number
        of round trips whatever its size.
        """
        with self.store.connect() as conn:
            runs = [row_to_run(row) for row in conn.execute(query).mappings()]
            if with_events and runs:
                events = self._events_of(conn, [run.run_id for run in runs])
                for run in runs:
                    run.phase_events = events.get(run.run_id, [])
        if with_phases and runs:
            phases = self._phases_of([run.run_id for run in runs])
            for run in runs:
                run.phases = phases.get(run.run_id, [])
        return runs

    def list_runs(
        self,
        limit: int = 50,
        offset: int = 0,
        person_name: str | None = None,
        status: str | None = None,
        source: str | None = None,
        order_by_completion: bool = False,
        with_events: bool = True,
    ) -> list[RunMetadata]:
        """List runs with optional filtering and explicit completion ordering.

        A caller that only shows summaries passes `with_events=False` and skips the events.
        """
        if order_by_completion and status != "completed":
            msg = "order_by_completion requires status='completed'"
            raise ValueError(msg)
        query = sa.select(*_SUMMARY_COLUMNS)
        if status:
            query = query.where(_RUNS.status == status)
        if source is not None:
            query = query.where(_RUNS.source == source)
        order = _COMPLETION_ORDER if order_by_completion else (_RUNS.created_at.desc(),)
        if person_name:
            return self._runs_about(person_name, query.order_by(*order), limit, offset, with_events)
        return self._select_runs(
            query.order_by(*order).limit(limit).offset(offset), with_events=with_events
        )

    def last_pacing_auto_run(self) -> RunMetadata | None:
        """The last completed automatic film that paces the next one.

        A film from a forced attempt (`auto run --force`, Run this suggestion) was asked for
        on purpose: the cooldown runs from the scheduled film before it.
        """
        forced = sa.select(automation_attempts.c.id).where(automation_attempts.c.forced.is_(True))
        query = (
            sa.select(*_SUMMARY_COLUMNS)
            .where(
                _RUNS.status == "completed",
                _RUNS.source == "auto",
                sa.or_(
                    _RUNS.automation_attempt_id.is_(None),
                    _RUNS.automation_attempt_id.not_in(forced),
                ),
            )
            .order_by(*_COMPLETION_ORDER)
            .limit(1)
        )
        runs = self._select_runs(query, with_events=False)
        return runs[0] if runs else None

    def _runs_about(
        self, name: str, ordered: sa.Select, limit: int, offset: int, with_events: bool = True
    ) -> list[RunMetadata]:
        """One page of the runs `name` is one of the people of, in `ordered`'s order.

        The names live in a JSON list, which SQLite and PostgreSQL search differently, so
        the match runs here over the two name columns and only the page is loaded whole.
        """
        names = ordered.with_only_columns(_RUNS.run_id, _RUNS.person_name, _RUNS.person_names)
        with self.store.connect() as conn:
            matching = [
                row.run_id
                for row in conn.execute(names)
                if RunMetadata(
                    run_id=row.run_id,
                    created_at=datetime.min,
                    person_name=row.person_name,
                    person_names=tuple(row.person_names or ()),
                ).is_about(name)
            ]
        page = matching[offset : offset + limit]
        if not page:
            return []
        runs = {
            run.run_id: run
            for run in self._select_runs(
                ordered.where(_RUNS.run_id.in_(page)), with_events=with_events
            )
        }
        return [runs[run_id] for run_id in page]

    def get_aggregate_stats(self) -> dict:
        """Get aggregate statistics across all runs."""
        per_run = (
            sa.select(sa.func.sum(phase_stats.c.duration_seconds).label("total"))
            .join(pipeline_runs, phase_stats.c.run_id == _RUNS.run_id)
            .where(_RUNS.status == "completed")
            .group_by(phase_stats.c.run_id)
            .subquery()
        )
        with self.store.connect() as conn:
            totals = conn.execute(
                sa.select(
                    sa.func.count().label("runs"),
                    sa.func.count().filter(_RUNS.status == "completed").label("completed"),
                    sa.func.count().filter(_RUNS.status == "failed").label("failed"),
                    sa.func.coalesce(sa.func.sum(_RUNS.output_duration_seconds), 0).label("out"),
                    sa.func.coalesce(sa.func.sum(_RUNS.clips_selected), 0).label("clips"),
                )
            ).one()
            processing: float = conn.execute(
                sa.select(sa.func.coalesce(sa.func.sum(phase_stats.c.duration_seconds), 0))
            ).scalar_one()
            average = conn.execute(sa.select(sa.func.avg(per_run.c.total))).scalar()
        return {
            "total_runs": totals.runs,
            "completed_runs": totals.completed,
            "failed_runs": totals.failed,
            "total_output_seconds": totals.out,
            "total_processing_seconds": processing,
            "avg_run_seconds": float(average or 0.0) if totals.completed > 0 else 0.0,
            "avg_clips": totals.clips / totals.runs if totals.runs > 0 else 0.0,
            "total_clips": totals.clips,
        }

    def get_last_run_of_type(
        self,
        memory_type: str,
        source: str | None = None,
        exclude_categories: Sequence[str] = (),
    ) -> RunMetadata | None:
        """Get the most recent completed run of a type, optionally scoped by source.

        ``exclude_categories`` leaves out runs a detector filed under those categories;
        a run with no category is always kept.
        """
        query = sa.select(pipeline_runs).where(
            _RUNS.memory_type == memory_type, _RUNS.status == "completed"
        )
        if source is not None:
            query = query.where(_RUNS.source == source)
        if exclude_categories:
            query = query.where(
                sa.or_(
                    _RUNS.memory_category.is_(None),
                    _RUNS.memory_category.not_in(list(exclude_categories)),
                )
            )
        runs = self._select_runs(query.order_by(*_COMPLETION_ORDER).limit(1), with_phases=False)
        return runs[0] if runs else None

    def get_last_run_of_category(
        self,
        memory_category: str,
        source: str | None = None,
    ) -> RunMetadata | None:
        """The most recent completed run a detector filed under this category.

        Backfill and the per-person months render as `monthly_highlights`, so only the
        category says which of them a film was.
        """
        query = sa.select(pipeline_runs).where(
            _RUNS.memory_category == memory_category, _RUNS.status == "completed"
        )
        if source is not None:
            query = query.where(_RUNS.source == source)
        runs = self._select_runs(query.order_by(*_COMPLETION_ORDER).limit(1), with_phases=False)
        return runs[0] if runs else None

    def get_generated_memory_keys(self) -> set[str]:
        """Get all memory_keys a finished film exists for.

        A cut recorded without rendering (`generate --no-render`, the web client's review) has
        no output yet: the memory is not made until a render of it is.
        """
        query = (
            sa.select(_RUNS.memory_key)
            .where(
                _RUNS.status == "completed",
                _RUNS.memory_key.is_not(None),
                _RUNS.output_path.is_not(None),
                _RUNS.output_path != "",
            )
            .distinct()
        )
        with self.store.connect() as conn:
            return set(conn.execute(query).scalars())

    def delivered_asset_ids(self) -> frozenset[str]:
        """Every Immich asset id this install recorded when it uploaded a finished film."""
        query = sa.select(_RUNS.immich_asset_id).where(
            _RUNS.immich_asset_id.is_not(None), sa.func.trim(_RUNS.immich_asset_id) != ""
        )
        with self.store.connect() as conn:
            return frozenset(conn.execute(query).scalars())

    def delivered_run_ids(self) -> list[str]:
        """The runs with an Immich asset recorded, oldest first: the films a re-label can reach."""
        query = (
            sa.select(_RUNS.run_id)
            .where(_RUNS.immich_asset_id.is_not(None), sa.func.trim(_RUNS.immich_asset_id) != "")
            .order_by(_RUNS.created_at, _RUNS.run_id)
        )
        with self.store.connect() as conn:
            return list(conn.execute(query).scalars())

    def get_run_by_automation_attempt(self, automation_attempt_id: str) -> RunMetadata | None:
        """Find the newest run of any status that one automation attempt started.

        The completed-only lookup answers delivery; this one answers "where did
        that attempt end up", which is the question a failed attempt raises.
        """
        query = (
            sa.select(pipeline_runs)
            .where(_RUNS.automation_attempt_id == automation_attempt_id)
            .order_by(_RUNS.created_at.desc(), _RUNS.run_id.desc())
            .limit(1)
        )
        runs = self._select_runs(query, with_phases=False)
        return runs[0] if runs else None

    def get_completed_run_by_automation_attempt(
        self,
        automation_attempt_id: str,
        *,
        memory_key: str,
    ) -> RunMetadata | None:
        """Find the completed auto run created by one exact automation attempt."""
        query = (
            sa.select(pipeline_runs)
            .where(
                _RUNS.automation_attempt_id == automation_attempt_id,
                _RUNS.memory_key == memory_key,
                _RUNS.source == "auto",
                _RUNS.status == "completed",
            )
            .order_by(_RUNS.created_at.desc())
            .limit(2)
        )
        runs = self._select_runs(query, with_phases=False)
        if len(runs) > 1:
            raise RuntimeError(
                f"Multiple completed auto runs matched automation attempt {automation_attempt_id}"
            )
        return runs[0] if runs else None
