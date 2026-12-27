"""The event a run's film shows, and the owner's word on it: right, another name, or no event."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from immich_memories.analysis.events.film import is_one_outing
from immich_memories.analysis.events.records import (
    Event,
    event_of,
    events_by_picture,
    forget_event,
    name_by_owner,
    take_out,
)
from immich_memories.config.loader import Config
from immich_memories.db import Store, open_store
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.operations.storyboard import read_storyboard
from immich_memories.titles.film_title import has_an_event_title
from immich_memories.tracking import RunDatabase
from immich_memories.web.dependencies import current_config
from immich_memories.web.schemas import EventChange, RunEvent

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])

# The film's pictures and when each was taken, on its own clock.
Shown = dict[str, datetime]


@router.get("/{run_id}/event", response_model=RunEvent)
def read_run_event(run_id: str, config: Annotated[Config, Depends(current_config)]) -> RunEvent:
    """What is known of the event this film shows. No days: this film is not of one outing."""
    store = open_store(config)
    return _answer(store, _shown(store, run_id))


@router.post("/{run_id}/event", response_model=RunEvent)
def change_run_event(
    run_id: str, change: EventChange, config: Annotated[Config, Depends(current_config)]
) -> RunEvent:
    """Keep the owner's name for the film's event, no name for no event, take one picture out of
    it, or forget what is known so the next film works it out again. No film is made here."""
    store = open_store(config)
    shown = _shown(store, run_id)
    if not shown:
        raise HTTPException(409, "This film does not show one outing, so it has no event.")
    if change.not_of_it is not None:
        event = events_by_picture(store, [change.not_of_it]).get(change.not_of_it)
        if event is None or change.not_of_it not in shown:
            raise HTTPException(404, "That picture is not one of this film's event.")
        take_out(store, event.id, change.not_of_it)
    elif change.again:
        for event_id in {event.id for event in events_by_picture(store, shown).values()}:
            forget_event(store, event_id)
    else:
        span = min(shown.values()), max(shown.values())
        event = event_of(store, shown, span, None) or Event(*span)
        name_by_owner(store, event, change.name, shown, span)
    return _answer(store, shown)


def _shown(store: Store, run_id: str) -> Shown:
    run = RunDatabase(store).get_run(run_id)
    if run is None:
        raise HTTPException(404, "Run not found. It may have been removed.")
    attempt = attempt_dir_for_run(run_id, store=store)
    board = read_storyboard(attempt) if attempt else None
    if board is None or not has_an_event_title(run.memory_type):
        return {}
    shown = {
        shot.asset_id: datetime.fromisoformat(shot.taken).replace(tzinfo=None)
        for shot in board.shots
    }
    return shown if is_one_outing({when.date() for when in shown.values()}) else {}


def _answer(store: Store, shown: Shown) -> RunEvent:
    days: list[date] = sorted({when.date() for when in shown.values()})
    known = events_by_picture(store, shown)
    if not known:
        return RunEvent(days=days)
    # The one with a name, then one with a question, then the one with most of the pictures.
    held = list(known.values())
    best = max(held, key=lambda e: (e.shown is not None, e.status == "question", held.count(e)))
    return RunEvent(
        days=days,
        name=best.shown,
        choices=list(best.choices) if best.status == "question" else [],
        source=best.source,
        page=best.page,
        looked=True,
        pictures=[asset_id for asset_id in shown if known.get(asset_id) == best]
        if best.shown
        else [],
    )
