"""A finished film as somebody watched it: its numbered shots, its cards, what was drawn, and why.

Feedback names a place in the film. This puts what the run kept together so a number or a time
finds the shot, group, ramp, card or join that was there: the storyboard, the plan's row of each
shot, the dynamic plan's units, and the parts the render noted (`film_timeline.film_parts`). A film
that noted none (an older one, or one an older render worker drew) still has its shots; what joined them
is then not known.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.units import GROUP, JOIN, PASSAGE, RUN, SHOT, Unit
from immich_memories.db import Store
from immich_memories.operations.film_storyboard import (
    film_carriers,
    film_edits_of_run,
    run_storyboard,
)
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.operations.storyboard import Shot
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.tracking.span_store import SpanStore

__all__ = ["FilmShot", "FilmView", "Piece", "film_view"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FilmShot:
    """One shot of the cut, by its number in the film, with the plan's own row about it."""

    number: int
    asset_id: str
    start: float
    seconds: float
    motion: bool
    row: Mapping[str, Any] = field(default_factory=dict)

    @property
    def taken(self) -> datetime | None:
        """When it was taken, to compare with its neighbours; never written anywhere."""
        try:
            return datetime.fromisoformat(str(self.row.get("taken") or "")).replace(tzinfo=None)
        except ValueError:
            return None


@dataclass(frozen=True, slots=True)
class Piece:
    """What fills the screen from one join to the next: a shot, several together, or a card."""

    start: float
    seconds: float
    shots: tuple[int, ...] = ()
    unit: Unit | None = None
    # How many pictures the unit shows: one whose picture was lost has fewer than planned.
    pictures: int = 0
    title: bool = False
    map: bool = False
    # The join it leaves by; None when it is the last, or when nobody noted the joins.
    join: str | None = None

    @property
    def is_group(self) -> bool:
        return len(self.shots) > 1 or (self.unit is not None and self.unit.kind in (GROUP, RUN))


@dataclass(frozen=True, slots=True)
class FilmView:
    """The film a run left, ready to be pointed at. `record` is the run's own diagnostics."""

    memory_type: str
    seconds: float
    shots: tuple[FilmShot, ...]
    pieces: tuple[Piece, ...]
    units: tuple[Unit, ...]
    # Whether the render noted its parts: only then is a card or a join known.
    noted: bool
    record: Mapping[str, Any]
    system: Mapping[str, Any]

    def shot(self, asset_id: str | None) -> FilmShot | None:
        return next((shot for shot in self.shots if shot.asset_id == asset_id), None)

    def piece_of(self, shot: FilmShot) -> int | None:
        """The index of the piece that shows this shot."""
        return next((i for i, piece in enumerate(self.pieces) if shot.number in piece.shots), None)

    def piece_at(self, seconds: float) -> int | None:
        """The index of the piece on screen at this second; during a join, the one coming in."""
        begun = [i for i, piece in enumerate(self.pieces) if piece.start <= seconds]
        return begun[-1] if begun else (0 if self.pieces else None)

    def ramp_of(self, shot: FilmShot) -> Unit | None:
        """The unit that changes how fast this shot plays."""
        return next(
            (unit for unit in self.units if unit.kind == SHOT and shot.asset_id in unit.chosen),
            None,
        )


def film_view(store: Store, run_id: str) -> FilmView:
    """What the run's film showed. Raises `LookupError` for a run that isn't there.

    A run that left no cut has no shots: only the film as a whole can be spoken about.
    """
    run = RunDatabase(store).get_run(run_id)
    if run is None:
        raise LookupError(f"No run {run_id}. `immich-memories runs list` shows them.")
    record = SpanStore(store).diagnostics(run_id)
    attempt = attempt_dir_for_run(run_id, store=store)
    noted = [part for part in record.get("film_parts") or () if isinstance(part, dict)]
    times = {key: _span(part) for part in noted for key in part.get("shots") or ()}
    board = run_storyboard(store, run, attempt) if attempt else None
    rows = {}
    if attempt and board:
        edits = film_edits_of_run(store, run, attempt)
        rows = {str(row.get("asset_id")): row for row in film_carriers(attempt, edits)}
    shots = tuple(
        _film_shot(number, shot, times.get(shot.asset_id), rows.get(shot.asset_id, {}))
        for number, shot in enumerate(board.shots if board else (), 1)
    )
    planned = _units(attempt)
    units = _drawn_units(noted, planned) if noted else planned
    pieces = _noted_pieces(noted, shots, units) if noted else _shot_pieces(shots, units)
    ends = max((piece.start + piece.seconds for piece in pieces), default=0.0)
    return FilmView(
        memory_type=run.memory_type or "",
        seconds=run.output_duration_seconds or ends,
        shots=shots,
        pieces=pieces,
        units=units,
        noted=bool(noted),
        record=record,
        system=run.system_info.to_dict() if run.system_info else {},
    )


def _span(part: Mapping[str, Any]) -> tuple[float, float]:
    return float(part.get("start") or 0.0), float(part.get("seconds") or 0.0)


def _film_shot(
    number: int, shot: Shot, noted: tuple[float, float] | None, row: Mapping[str, Any]
) -> FilmShot:
    start, seconds = noted or (shot.start, shot.seconds)
    return FilmShot(number, shot.asset_id, start, seconds, shot.motion, row)


def _units(attempt: Path | None) -> tuple[Unit, ...]:
    if attempt is None:
        return ()
    try:
        plan = read_dynamic_plan(attempt)
    except (OSError, ValueError):
        logger.debug("The dynamic plan could not be read", exc_info=True)
        return ()
    return plan.units if plan else ()


def _drawn_units(noted: list[dict[str, Any]], planned: tuple[Unit, ...]) -> tuple[Unit, ...]:
    """The planned units that are in the film: a render can leave one out, or a join of it."""
    drawn = {part.get("key") for part in noted if part.get("unit")}
    joins = {
        (part["shots"][-1], part.get("join"))
        for part in noted
        if part.get("shots") and not part.get("card")
    }
    return tuple(
        unit
        for unit in planned
        if ((unit.chosen[0], unit.effect) in joins if unit.kind == JOIN else unit.key in drawn)
    )


def _noted_pieces(
    noted: list[dict[str, Any]], shots: tuple[FilmShot, ...], units: tuple[Unit, ...]
) -> tuple[Piece, ...]:
    numbers = {shot.asset_id: shot.number for shot in shots}
    # A ramp changes its shot and nothing around it; every other unit fills the screen itself.
    whole = [unit for unit in units if unit.kind in (GROUP, RUN, PASSAGE)]
    by_key = {unit.key: unit for unit in whole}
    pieces = []
    for part in noted:
        held, made = part.get("shots") or (), part.get("unit") or {}
        unit = by_key.get(str(part.get("key") or "")) if made else None
        start, seconds = _span(part)
        pieces.append(
            Piece(
                start,
                seconds,
                tuple(numbers[k] for k in held if k in numbers),
                unit,
                pictures=made.get("pictures") or (len(unit.pictures) if unit else 0),
                title=part.get("title") is True,
                map=part.get("map") is True or (unit is not None and unit.kind == PASSAGE),
                join=part.get("join"),
            )
        )
    return tuple(pieces)


def _shot_pieces(shots: tuple[FilmShot, ...], units: tuple[Unit, ...]) -> tuple[Piece, ...]:
    """The pieces of a film that noted none: its shots, those at one moment on one screen."""
    groups = {key: unit for unit in units if unit.kind == GROUP for key in unit.chosen}
    together: list[list[FilmShot]] = []
    for shot in shots:
        last = together[-1][-1] if together else None
        if last and shot.seconds and (last.start, last.seconds) == (shot.start, shot.seconds):
            together[-1].append(shot)
        else:
            together.append([shot])
    return tuple(
        Piece(
            held[0].start,
            held[0].seconds,
            tuple(shot.number for shot in held),
            unit := next((groups[s.asset_id] for s in held if s.asset_id in groups), None),
            len(unit.pictures) if unit else 0,
        )
        for held in together
    )
