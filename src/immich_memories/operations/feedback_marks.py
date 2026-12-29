"""What somebody thought of a film, kept with its run: where, what, and because of what.

A mark points at a shot by its number or at a second of the film. The reasons are a short list, so
that many people's marks can be counted together; whatever doesn't fit is `other`, with a note.
Marks and notes live in the run's own record in the store. Nothing sends them anywhere.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from immich_memories.db import Store
from immich_memories.operations.film_parts import FilmShot, FilmView, film_view
from immich_memories.tracking.span_store import SpanStore

__all__ = [
    "MISSING",
    "PICTURE",
    "REASONS",
    "WHATS",
    "Mark",
    "MarkRefused",
    "clock",
    "mark_film",
    "read_marks",
    "remove_mark",
]

PICTURE, JOIN, GROUP, RAMP, MAP = "picture", "join", "group", "ramp", "map"
TITLE, MUSIC, MISSING = "title", "music", "missing"

OF_A_PICTURE = (
    "not-in-film",
    "looks-like-another",
    "badly-cut",
    "wrong-moment",
    "nice",
    "other",
)
OF_THE_REST = ("wrong", "too-busy", "too-fast", "nice", "other")
SHOULD_BE_IN = "should-be-in"

# Every reason a mark may give, by what it is about.
REASONS: Mapping[str, tuple[str, ...]] = {
    PICTURE: OF_A_PICTURE,
    JOIN: OF_THE_REST,
    GROUP: OF_THE_REST,
    RAMP: OF_THE_REST,
    MAP: OF_THE_REST,
    TITLE: OF_THE_REST,
    MUSIC: OF_THE_REST,
    MISSING: (SHOULD_BE_IN,),
}
WHATS = tuple(REASONS)
# These can be about the film as a whole; the others need a place in it.
_WHOLE_FILM = (TITLE, MUSIC, MISSING)

_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?")
_RECORD = "feedback"


class MarkRefused(ValueError):
    """The mark points at nothing, or gives a reason that isn't one; the message says what is."""


@dataclass(frozen=True, slots=True)
class Mark:
    """One remark. `seconds` is where in the film, `asset_id` the shot it is about."""

    what: str
    because: str
    seconds: float | None = None
    asset_id: str | None = None
    note: str = ""


def clock(seconds: float) -> str:
    """A second of the film as a player shows it."""
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def read_marks(store: Store, run_id: str) -> tuple[Mark, ...]:
    """The marks on this run's film, in the order they were made."""
    return tuple(Mark(**row) for row in SpanStore(store).diagnostics(run_id).get(_RECORD) or ())


def mark_film(
    store: Store,
    run_id: str,
    *,
    what: str = PICTURE,
    because: str | None = None,
    at: str | None = None,
    note: str = "",
) -> Mark:
    """Keep one remark. `at` is a shot's number ("7") or a time in the film ("1:23")."""
    view = film_view(store, run_id)
    mark = Mark(what, _reason(what, because), note=note.strip(), **_place(view, what, at))
    _keep(store, run_id, (*read_marks(store, run_id), mark))
    return mark


def remove_mark(store: Store, run_id: str, number: int) -> None:
    """Take back the mark with this number, counted from 1."""
    marks = read_marks(store, run_id)
    if not 1 <= number <= len(marks):
        raise MarkRefused(f"There is no mark {number}; this film has {len(marks)}.")
    _keep(store, run_id, marks[: number - 1] + marks[number:])


def _keep(store: Store, run_id: str, marks: tuple[Mark, ...]) -> None:
    spans = SpanStore(store)
    if not spans.diagnostics(run_id):
        raise MarkRefused("This run kept no record to hold a mark. Make the film again to mark it.")
    spans.amend(run_id, **{_RECORD: [asdict(mark) for mark in marks]})


def _reason(what: str, because: str | None) -> str:
    if what not in REASONS:
        raise MarkRefused(f"A mark is about one of: {', '.join(WHATS)}.")
    if what == MISSING:
        return SHOULD_BE_IN
    if because not in REASONS[what]:
        raise MarkRefused(f"For a {what}, say why with one of: {', '.join(REASONS[what])}.")
    return because


def _place(view: FilmView, what: str, at: str | None) -> _Place:
    if at is None or not at.strip():
        if what in _WHOLE_FILM:
            return {}
        raise MarkRefused(f"Say which {what}: a shot's number, or a time in the film like 1:23.")
    return _FINDERS[what](view, _asked(view, at.strip()))


@dataclass(frozen=True, slots=True)
class _Asked:
    """A place in the film: a second, and the shot there. `counted` says it came as a number."""

    seconds: float
    shot: FilmShot | None
    counted: bool


def _asked(view: FilmView, at: str) -> _Asked:
    if at.isdecimal():
        if not view.shots:
            raise MarkRefused("This run kept no shots to count. Only the whole film can be marked.")
        if not 1 <= int(at) <= len(view.shots):
            raise MarkRefused(f"This film's shots are 1 to {len(view.shots)}.")
        shot = view.shots[int(at) - 1]
        return _Asked(shot.start, shot, counted=True)
    if (time := _TIME.fullmatch(at)) is None:
        raise MarkRefused("Give a shot's number, like 7, or a time in the film, like 1:23.")
    hours, minutes, rest = (int(part or 0) for part in time.groups())
    seconds = hours * 3600.0 + minutes * 60 + rest
    if view.seconds and seconds > view.seconds + 1:
        raise MarkRefused(f"This film ends at {clock(view.seconds)}.")
    return _Asked(seconds, _shot_at(view, seconds), counted=False)


def _shot_at(view: FilmView, seconds: float) -> FilmShot | None:
    """The shot on screen at this second, or else the nearest one: a card may be up."""
    begun = [shot for shot in view.shots if shot.start <= seconds < shot.start + shot.seconds]
    if begun:
        return begun[-1]
    return min(
        view.shots,
        key=lambda s: max(s.start - seconds, seconds - s.start - s.seconds),
        default=None,
    )


_Place = dict[str, Any]


def _the_shot(_view: FilmView, asked: _Asked) -> _Place:
    if asked.shot is None:
        raise MarkRefused("This run kept no shots. Only the whole film can be marked.")
    return {"seconds": asked.shot.start, "asset_id": asked.shot.asset_id}


def _the_group(view: FilmView, asked: _Asked) -> _Place:
    index = (
        view.piece_of(asked.shot) if asked.counted and asked.shot else view.piece_at(asked.seconds)
    )
    if index is None or not view.pieces[index].is_group:
        raise MarkRefused("There is no group of pictures there.")
    piece = view.pieces[index]
    held = view.shots[piece.shots[0] - 1].asset_id if piece.shots else None
    return {"seconds": piece.start, "asset_id": held}


def _the_ramp(view: FilmView, asked: _Asked) -> _Place:
    if asked.shot is None or view.ramp_of(asked.shot) is None:
        raise MarkRefused("There is no speed ramp in that shot.")
    return {"seconds": asked.shot.start, "asset_id": asked.shot.asset_id}


def _the_join(view: FilmView, asked: _Asked) -> _Place:
    """The join after a shot asked by its number; by a time, the join nearest to it."""
    later = view.pieces[1:]
    if not later:
        raise MarkRefused("This film has no join to mark.")
    after = view.piece_of(asked.shot) if asked.counted and asked.shot else None
    if after is not None:
        return {"seconds": later[min(after, len(later) - 1)].start}
    return {"seconds": min(later, key=lambda piece: abs(piece.start - asked.seconds)).start}


def _the_map(view: FilmView, asked: _Asked) -> _Place:
    maps = [piece for piece in view.pieces if piece.map]
    if not maps and view.noted:
        raise MarkRefused("There is no map in this film.")
    nearest = min(maps, key=lambda piece: abs(piece.start - asked.seconds), default=None)
    return {"seconds": nearest.start if nearest else asked.seconds}


def _the_time(_view: FilmView, asked: _Asked) -> _Place:
    return {"seconds": asked.seconds, "asset_id": asked.shot.asset_id if asked.shot else None}


_FINDERS: Mapping[str, Callable[[FilmView, _Asked], _Place]] = {
    PICTURE: _the_shot,
    JOIN: _the_join,
    GROUP: _the_group,
    RAMP: _the_ramp,
    MAP: _the_map,
    TITLE: _the_time,
    MUSIC: _the_time,
    MISSING: _the_time,
}
