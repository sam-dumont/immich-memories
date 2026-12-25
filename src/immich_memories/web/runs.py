"""Run history: the records `immich-memories runs` prints, as JSON."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.operational_warnings import worded_for
from immich_memories.operations.auto_output import output_log_path
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.operations.storyboard import read_storyboard
from immich_memories.processing.render_inputs import read_cut_titles
from immich_memories.tracking import RunDatabase
from immich_memories.tracking.models import RunMetadata
from immich_memories.web.dependencies import UiLocale, current_config
from immich_memories.web.film_files import local_film
from immich_memories.web.schemas import PhaseTiming, RunDetail, RunPage, RunSummary

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


# Enough pictures for a card's strip; the whole cut is one request away.
_PREVIEW_SHOTS = 8


def _preview(attempt: Path | None) -> list[str]:
    board = read_storyboard(attempt) if attempt else None
    return [shot.asset_id for shot in board.shots[:_PREVIEW_SHOTS]] if board else []


def _album_name(attempt: Path | None) -> str | None:
    """The album the cut was made from. The run keeps its film type alone, which is a trip's
    when the album is one; the cut keeps the album's name beside its titles."""
    kept = read_cut_titles(attempt) if attempt else None
    name = kept.preset_params.get("album_name") if kept else None
    return name if isinstance(name, str) and name else None


def _film_available(record: RunMetadata) -> bool:
    """Whether the local file is still on disk, not merely whether one was ever made.

    A delivered run has its local film reclaimed once Immich confirms the
    upload; the run page reads `delivery_status` to tell that apart from a
    file that is simply missing.
    """
    return local_film(record) is not None


def _summary(config: Config, record: RunMetadata) -> RunSummary:
    attempt = attempt_dir_for_run(record.run_id, store=open_store(config))
    return RunSummary(
        run_id=record.run_id,
        status=record.status,
        source=record.source,
        created_at=record.created_at,
        memory_type=record.memory_type,
        people=list(record.people),
        album_name=_album_name(attempt),
        date_range_start=record.date_range_start,
        date_range_end=record.date_range_end,
        preview_asset_ids=_preview(attempt),
        film=bool(record.output_path),
        film_available=_film_available(record),
    )


@router.get("", response_model=RunPage)
def list_runs(
    config: Annotated[Config, Depends(current_config)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: Literal["completed", "failed", "running", "cancelled", "interrupted"] | None = None,
) -> RunPage:
    """Runs newest first, each with the first pictures its saved cut plays."""
    store = open_store(config)
    # A run whose process died is marked interrupted by the scheduler's tick, not here:
    # a read must not be the thing that writes.
    records = RunDatabase(store).list_runs(
        limit=limit + 1, offset=offset, status=status, with_events=False
    )
    return RunPage(
        runs=[_summary(config, record) for record in records[:limit]],
        next_offset=offset + limit if len(records) > limit else None,
    )


def _child_output(config: Config, record: RunMetadata) -> Path | None:
    # `generate --automation-attempt-id` takes any string; only an id automation opened
    # addresses a transcript.
    if not record.automation_attempt_id:
        return None
    try:
        log = output_log_path(config.cache.cache_path, record.automation_attempt_id)
    except ValueError:
        return None
    return log if log.is_file() else None


def _record(config: Config, run_id: str) -> RunMetadata:
    record = RunDatabase(open_store(config)).get_run(run_id)
    if record is None:
        raise HTTPException(404, "Run not found. It may have been removed.")
    return record


@router.get("/{run_id}", response_model=RunDetail)
def read_run(
    run_id: str, config: Annotated[Config, Depends(current_config)], locale: UiLocale
) -> RunDetail:
    """One run as `runs show` reads it: outcome, output, delivery, warnings and phase timings."""
    record = _record(config, run_id)
    summary = _summary(config, record)
    return RunDetail(
        **summary.model_dump(),
        completed_at=record.completed_at,
        output_path=record.output_path,
        delivery_status=record.delivery_status.value,
        delivery_error=worded_for(config, record.delivery_error, locale)
        if record.delivery_error
        else None,
        immich_asset_id=record.immich_asset_id,
        immich_asset_url=config.immich.asset_url(record.immich_asset_id),
        immich_album_id=record.immich_album_id,
        immich_album_url=config.immich.album_url(record.immich_album_id),
        warnings=[worded_for(config, warning, locale) for warning in record.warnings],
        phases=[
            PhaseTiming(
                name=phase.phase_name,
                seconds=phase.duration_seconds,
                errors=[str(error) for error in phase.errors],
            )
            for phase in record.phases
        ],
        clips_selected=record.clips_selected,
        has_cut=bool(summary.preview_asset_ids),
        child_output=_child_output(config, record) is not None,
    )


@router.get("/{run_id}/child-output", response_class=FileResponse)
def child_output(run_id: str, config: Annotated[Config, Depends(current_config)]) -> FileResponse:
    """The retained output of an automatic run, credentials already removed when it was kept."""
    log = _child_output(config, _record(config, run_id))
    if log is None:
        raise HTTPException(404, "No child output was retained for this run.")
    return FileResponse(log, media_type="text/plain", filename=f"{run_id}-output.log")
