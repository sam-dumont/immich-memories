"""Why a cut failed, for the Create page: what its admission dropped, or a period not over.

The CLI child writes what source admission dropped onto its attempt record
(`AdmissionDrops.as_record`) when nothing was left to choose from; the page shows the counts and
offers the setting named in `fix`.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from immich_memories.operations.cut_progress import read_latest_attempt
from immich_memories.web.schemas import EmptyCut, UnfinishedPeriod


def empty_cut_of(cut_root: Path | None) -> EmptyCut | None:
    """The counts a failed cut's latest attempt recorded; None when it failed another way."""
    record = read_latest_attempt(cut_root) or {}
    drops = record.get("admission_drops")
    if not drops:
        return None
    try:
        return EmptyCut.model_validate(drops)
    except ValidationError:
        return None


def unfinished_period_of(progress: dict) -> UnfinishedPeriod | None:
    """The period a failed cut or render was refused for (`check_unfinished_period`), from
    its progress file, so the page can offer the override; None when it failed another way."""
    refused = progress.get("unfinished_period")
    try:
        return UnfinishedPeriod.model_validate(refused) if refused else None
    except ValidationError:
        return None
