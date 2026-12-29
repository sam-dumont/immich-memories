"""Marks on a finished film, from its run page: what was wrong or nice, and the text to share."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.operations.feedback_marks import (
    REASONS,
    MarkRefused,
    mark_film,
    read_marks,
    remove_mark,
)
from immich_memories.tracking.report_service import report_for_run
from immich_memories.web.dependencies import current_config

router = APIRouter(prefix="/api/v1/runs", tags=["feedback"])


class MarkRequest(BaseModel):
    """One remark. `at` is a shot's number or a time in the film, as somebody types it."""

    model_config = ConfigDict(extra="forbid")

    what: str
    because: str | None = None
    at: str | None = Field(default=None, max_length=20)
    note: str = Field(default="", max_length=1000)


class FilmMark(BaseModel):
    """One kept remark, by its number from 1."""

    number: int
    what: str
    because: str
    seconds: float | None
    note: str


class FilmFeedback(BaseModel):
    """The film's marks, the reasons a mark may give, and the whole text that would be shared."""

    marks: list[FilmMark]
    reasons: dict[str, list[str]]
    text: str


def _feedback(config: Config, run_id: str, include_notes: bool) -> FilmFeedback:
    store = open_store(config)
    try:
        # The report's own redaction runs over the text too: a note may name somebody it knows.
        report = report_for_run(store, config, run_id, include_notes=include_notes)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    marks = [
        FilmMark(
            number=number,
            what=mark.what,
            because=mark.because,
            seconds=mark.seconds,
            note=mark.note,
        )
        for number, mark in enumerate(read_marks(store, run_id), 1)
    ]
    return FilmFeedback(
        marks=marks,
        reasons={what: list(reasons) for what, reasons in REASONS.items()},
        text=report.data.get("feedback", {}).get("text", ""),
    )


@router.get("/{run_id}/feedback", responses={404: {}})
def film_feedback(
    run_id: str, config: Annotated[Config, Depends(current_config)], include_notes: bool = False
) -> FilmFeedback:
    """The marks on this film and exactly what copying them would share. Nothing is sent."""
    return _feedback(config, run_id, include_notes)


@router.post("/{run_id}/feedback", responses={404: {}, 422: {}})
def add_mark(
    run_id: str, asked: MarkRequest, config: Annotated[Config, Depends(current_config)]
) -> FilmFeedback:
    """Keep one remark on the run."""
    try:
        mark_film(open_store(config), run_id, **asked.model_dump())
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except MarkRefused as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    return _feedback(config, run_id, include_notes=False)


@router.delete("/{run_id}/feedback/{number}", responses={404: {}})
def take_back(
    run_id: str, number: int, config: Annotated[Config, Depends(current_config)]
) -> FilmFeedback:
    """Take back the remark with this number."""
    try:
        remove_mark(open_store(config), run_id, number)
    except MarkRefused as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    return _feedback(config, run_id, include_notes=False)
