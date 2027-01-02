"""The text somebody can share about a film they marked: what was wrong, why it was so, and no more.

Everything in it is a number, a yes or no, or a word from the app's own lists; a word that is on
none of them comes out as `other`. So no name, place, date, caption, id or path can be in it,
whatever a run kept. Days are never named, only compared: the same moment, the same day, a later
one, and how the gap measures against this film's usual gap. Only a note is free text: it is left
out unless it is asked for, and then it is what the person typed.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import pairwise
from statistics import median
from typing import Any, get_args

from immich_memories import __version__
from immich_memories.analysis.dynamic.cost import CHAIN, LIVE_HOLD, PARALLAX
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.stories.replies import WEIGHT_ROLE
from immich_memories.audio.genre_roster import GENRES
from immich_memories.config.models.render import ScaleMode
from immich_memories.memory_types.registry import MemoryType
from immich_memories.operations import feedback_marks as marks_of
from immich_memories.operations.feedback_marks import REASONS, Mark, clock
from immich_memories.operations.film_parts import FilmShot, FilmView, Piece
from immich_memories.processing import group_grids
from immich_memories.processing.drawn_joins import PLAYED_JOINS
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.hardware import HWAccelBackend
from immich_memories.processing.join_policy import CUT, DIP, FADE, LONG_FADE
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

__all__ = ["feedback_data", "feedback_text"]

OTHER = "other"
NOT_NOTED = "not recorded"
# A chat such as Discord takes this many characters in one message.
_ONE_MESSAGE = 2000

_JOINS = PLAYED_JOINS | {CUT, FADE, LONG_FADE, DIP, "crossfade"}
_EFFECTS = frozenset(
    {
        group_grids.WALL,
        group_grids.MOSAIC,
        group_grids.CAROUSEL,
        group_grids.STACK,
        group_grids.CLOUD,
        group_grids.LARGE,
        group_grids.ONE_PERSON,
        group_grids.STILLS,
        group_grids.BURST,
        group_grids.INSET,
        group_grids.INSET_BURST,
        group_grids.SPLIT,
        FACE_RUN,
        ROUTE_TILTED,
        ROUTE_ABOVE,
        SPEED_RAMP,
        LIVE_HOLD,
        PARALLAX,
        CHAIN,
        *PLAYED_JOINS,
    }
)
_SYSTEMS = ("darwin", "linux", "windows")
_CHIPS = ("arm64", "aarch64", "x86_64", "amd64")
_INSTALLS = ("Kubernetes", "Docker", "source", "pip")
_ACCELERATORS = frozenset(HWAccelBackend)
_LEVELS = frozenset({"off", "auto", "light", "medium", "heavy"})
_SCALE_MODES = get_args(ScaleMode)
# A build between releases says how far on it is; what a packager wrote after `+` is left out.
_VERSION = re.compile(r"(\d+(?:\.\d+){1,2}(?:(?:rc|a|b)\d+)?(?:\.dev\d+)?)(?:\+.*)?")


def _word(value: Any, known: Collection[str]) -> str:
    """The value when the app has a list with it, and `other` when it hasn't."""
    return value if isinstance(value, str) and value in known else OTHER


def _yes(value: Any) -> str:
    return "yes" if value else "no"


def _number(value: Any) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def feedback_text(film: FilmView, marks: Sequence[Mark], *, include_notes: bool = False) -> str:
    """The film's marks as plain text, for an issue or a chat."""
    lines = [*_head(film), ""]
    for number, mark in enumerate(marks, 1):
        lines.append(f"{number}. {_title(film, mark)}")
        lines += [f"   {line}" for line in _said(film, mark)]
        if include_notes and mark.note:
            lines.append(f'   note, as typed: "{" ".join(mark.note.split())}"')
    if left := 0 if include_notes else sum(bool(mark.note) for mark in marks):
        lines += ["", f"Notes left out: {left}"]
    return "\n".join(lines) + "\n"


def feedback_data(
    film: FilmView, marks: Sequence[Mark], *, include_notes: bool = False
) -> dict[str, Any]:
    """The same as data, for `report --json`: the marks to count, and the text itself."""
    text = feedback_text(film, marks, include_notes=include_notes)
    return {
        "marks": [
            {
                "what": _word(mark.what, REASONS),
                "because": _word(mark.because, REASONS.get(mark.what, ())),
                "seconds": mark.seconds,
            }
            for mark in marks
        ],
        "notes_left_out": 0 if include_notes else sum(bool(mark.note) for mark in marks),
        "fits_one_message": len(text) <= _ONE_MESSAGE,
        "text": text,
    }


def _head(film: FilmView) -> list[str]:
    release = _VERSION.fullmatch(str(film.record.get("version") or __version__))
    version = release[1] if release else OTHER
    videos = sum(shot.motion for shot in film.shots)
    starred = sum(shot.row.get("favourite") is True for shot in film.shots)
    kind = _word(film.memory_type, frozenset(MemoryType)).replace("_", " ")
    counts = (
        f"{_many(len(film.shots), 'shot')} ({_many(len(film.shots) - videos, 'photo')}, "
        f"{_many(videos, 'video')}), {starred} starred"
        if film.shots
        else "shots not recorded"
    )
    return [
        f"Immich Memories film feedback, {version}",
        f"Film: {kind}, {clock(film.seconds)}, {counts}",
        _machine(film),
        _effects(film),
    ]


def _known(film: FilmView) -> str:
    """Without the film's own notes only the plan is known, and a render can leave some of it out."""
    return "drawn" if film.noted else "planned"


def _many(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _machine(film: FilmView) -> str:
    system, install = film.system, _word(film.record.get("install_method"), _INSTALLS)
    if not system:
        return f"Machine: {NOT_NOTED}, {install}"
    backend = _word(system.get("hw_accel_backend") or "none", _ACCELERATORS)
    return (
        f"Machine: {_word(system.get('platform'), _SYSTEMS)} "
        f"{_word(system.get('machine_arch'), _CHIPS)}, {install}, graphics {backend}"
    )


def _effects(film: FilmView) -> str:
    settings = film.record.get("film_settings")
    asked = settings.get("effects") if isinstance(settings, Mapping) else None
    level = asked.get("level") if isinstance(asked, Mapping) else None
    said = _word(level, _LEVELS) if level else NOT_NOTED
    drawn = Counter(_word(unit.effect, _EFFECTS) for unit in film.units)
    names = ", ".join(f"{name} {count}" for name, count in sorted(drawn.items()))
    frame = _word(
        settings.get("scale_mode") if isinstance(settings, Mapping) else None, _SCALE_MODES
    )
    return f"Effects: {said}; {_known(film)}: {names or 'none'}; framing {frame}"


def _title(film: FilmView, mark: Mark) -> str:
    what = _word(mark.what, REASONS)
    because = _word(mark.because, REASONS.get(mark.what, ()))
    shot = film.shot(mark.asset_id)
    when = f" at {clock(mark.seconds)}" if mark.seconds is not None else ""
    if what == marks_of.PICTURE and shot:
        kind = "video" if shot.motion else "photo"
        return f"Picture {shot.number} of {len(film.shots)}{when}, {kind}: {because}"
    if what == marks_of.JOIN:
        before = _numbered(film, _left(film, mark))
        return f"Join{f' after {before}' if before else ''}{when}: {because}"
    if what == marks_of.MISSING:
        return f"Missing{f' around {shot.number}' if shot else ''}{when}"
    beside = {marks_of.GROUP: "with", marks_of.RAMP: "in"}.get(what)
    return f"{what.capitalize()}{f' {beside} {shot.number}' if beside and shot else ''}{when}: {because}"


def _numbered(film: FilmView, piece: Piece | None) -> str:
    """The shot a piece ends on, or what it is when it shows none."""
    if piece is None:
        return ""
    if piece.shots:
        return str(piece.shots[-1])
    return "the map" if piece.map else "the title" if piece.title else "a card"


def _said(film: FilmView, mark: Mark) -> list[str]:
    say = _LINES.get(mark.what)
    return say(film, mark) if say else []


def _of_picture(film: FilmView, mark: Mark) -> list[str]:
    shot = film.shot(mark.asset_id)
    if shot is None:
        return []
    return [f"why: {_why(film, shot)}", f"film: {_beside(film, shot)}", _drawn(film, shot)]


def _why(film: FilmView, shot: FilmShot) -> str:
    """The signals the app chose it by, each beside what this film's shots usually have."""
    row = shot.row
    if not row.get("story_weight"):
        said = [NOT_NOTED]
    else:
        said = [
            f"weight {_word(row.get('story_weight'), WEIGHT_ROLE)}",
            f"role {_word(row.get('story_role'), frozenset(WEIGHT_ROLE.values()))}",
        ]
    if (worth := _number(row.get("standing"))) is not None:
        usual = median(w for s in film.shots if (w := _number(s.row.get("standing"))) is not None)
        said.append(f"worth {worth:g} (film {usual:g})")
    said.append(f"starred {_yes(row.get('favourite') is True)}")
    if others := len(row.get("moment_alternatives") or ()):
        said.append(f"picked from {others + 1} of its moment")
    if row.get("partner_of"):
        said.append("chosen to go beside another")
    if shot.motion:
        said += [
            f"speech {_yes(row.get('speech_regions'))}",
            f"music in it {_yes(row.get('has_music') is True)}",
            *_part_played(shot),
            *_movement(film, shot),
        ]
    return ", ".join(said)


def _part_played(shot: FilmShot) -> list[str]:
    """Which part of its recording a video plays, as shares of the whole."""
    whole, start = (_number(shot.row.get(key)) for key in ("raw_seconds", "start_time"))
    if not whole or start is None:
        return []
    return [f"plays {min(1.0, shot.seconds / whole):.0%} of it, from {start / whole:.0%}"]


def _movement(film: FilmView, shot: FilmShot) -> list[str]:
    moves = _number(shot.row.get("residual"))
    others = [m for s in film.shots if (m := _number(s.row.get("residual"))) is not None]
    usual = median(others) if others else 0
    return [f"movement {moves / usual:.1f}x the film's"] if moves is not None and usual else []


def _beside(film: FilmView, shot: FilmShot) -> str:
    """How long it plays and how near its neighbours are, measured against the film itself."""
    kin = [s.seconds for s in film.shots if s.motion == shot.motion and s.seconds]
    noun = "videos" if shot.motion else "photos"
    said = [f"{shot.seconds:.1f} s ({noun} here {median(kin or [0]):.1f} s)"]
    if shot.number > 1:
        before = film.shots[shot.number - 2]
        if near := _nearness(before, shot):
            said.append(f"{near} as {before.number}" if near.startswith("same") else near)
        if gap := _gap(film, before, shot):
            said.append(gap)
    return ", ".join(said)


def _nearness(one: FilmShot, other: FilmShot) -> str:
    moment = one.row.get("depicted_moment")
    if moment and moment == other.row.get("depicted_moment"):
        return "same moment"
    first, second = one.taken, other.taken
    if first is None or second is None:
        return ""
    return "same day" if first.date() == second.date() else "another day"


def _gap(film: FilmView, one: FilmShot, other: FilmShot) -> str:
    """The time between two shots as a multiple of the film's usual, which names no day."""

    def apart(first: datetime | None, second: datetime | None) -> float:
        return abs((second - first).total_seconds()) if first and second else 0.0

    usual = [g for a, b in pairwise(film.shots) if (g := apart(a.taken, b.taken))]
    here = apart(one.taken, other.taken)
    return f"gap {here / median(usual):.1f}x the usual" if here and usual else ""


def _drawn(film: FilmView, shot: FilmShot) -> str:
    index = film.piece_of(shot)
    piece = film.pieces[index] if index is not None else None
    said = [_shown(piece) if piece else "alone"]
    if ramp := film.ramp_of(shot):
        said.append(_word(ramp.effect, _EFFECTS))
    if index is None:
        return "drawn: not in the film"
    if not film.noted:
        return f"planned: {', '.join(said)}; drawn: {NOT_NOTED}"
    if index:
        said.append(f"{_joined(film.pieces[index - 1])} before")
    if index + 1 < len(film.pieces):
        said.append(f"{_joined(film.pieces[index])} after")
    return f"drawn: {', '.join(said)}"


def _shown(piece: Piece) -> str:
    if piece.unit and piece.is_group:
        return f"in a {_word(piece.unit.effect, _EFFECTS)} of {_pictures(piece)}"
    return f"beside {len(piece.shots) - 1} more" if len(piece.shots) > 1 else "alone"


def _pictures(piece: Piece) -> int:
    return piece.pictures or len(piece.shots)


def _joined(piece: Piece) -> str:
    return _word(piece.join, _JOINS)


def _entered(film: FilmView, mark: Mark) -> int | None:
    """The index of the piece a mark's second starts."""
    return next((i for i, p in enumerate(film.pieces) if p.start == mark.seconds), None)


def _left(film: FilmView, mark: Mark) -> Piece | None:
    index = _entered(film, mark)
    return film.pieces[index - 1] if index else None


def _of_join(film: FilmView, mark: Mark) -> list[str]:
    index = _entered(film, mark)
    if not index:
        return [f"drawn: {NOT_NOTED}"]
    left, into = film.pieces[index - 1], film.pieces[index]
    said = [
        _joined(left) if film.noted else NOT_NOTED,
        f"{_kind(film, left)} to {_kind(film, into)}",
    ]
    if left.shots and into.shots:
        near = _nearness(film.shots[left.shots[-1] - 1], film.shots[into.shots[0] - 1])
        said += [near] if near else []
    return [f"drawn: {', '.join(said)}"]


def _kind(film: FilmView, piece: Piece) -> str:
    if piece.is_group:
        return "group"
    if piece.shots:
        return "video" if film.shots[piece.shots[0] - 1].motion else "photo"
    return "map" if piece.map else "title" if piece.title else "card"


def _of_group(film: FilmView, mark: Mark) -> list[str]:
    index = _entered(film, mark)
    if index is None:
        return [f"drawn: {NOT_NOTED}"]
    piece = film.pieces[index]
    effect = _word(piece.unit.effect, _EFFECTS) if piece.unit else "shared screen"
    return [f"{_known(film)}: {effect}, {_pictures(piece)} pictures, {piece.seconds:.1f} s"]


def _of_ramp(film: FilmView, mark: Mark) -> list[str]:
    shot = film.shot(mark.asset_id)
    unit: Unit | None = film.ramp_of(shot) if shot else None
    if shot is None or unit is None:
        return [f"drawn: {NOT_NOTED}"]
    return [f"{_known(film)}: {_word(unit.effect, _EFFECTS)}", f"why: {_why(film, shot)}"]


def _of_map(film: FilmView, mark: Mark) -> list[str]:
    index = _entered(film, mark)
    if not film.noted or index is None:
        return [f"drawn: {NOT_NOTED}"]
    piece = film.pieces[index]
    kind = (
        _word(piece.unit.effect, _EFFECTS) if piece.unit else "opening" if piece.title else "place"
    )
    return [f"drawn: {kind}, {piece.seconds:.1f} s"]


def _of_title(film: FilmView, _mark: Mark) -> list[str]:
    piece = next((piece for piece in film.pieces if piece.title), None)
    if piece is None:
        return [f"drawn: {NOT_NOTED}"]
    return [f"drawn: {'map' if piece.map else 'words'}, {piece.seconds:.1f} s"]


def _of_music(film: FilmView, _mark: Mark) -> list[str]:
    asked = film.record.get("music")
    if not isinstance(asked, Mapping):
        return [f"made: {NOT_NOTED}"]
    return [f"made: genre {_word(asked.get('genre'), GENRES)}"]


def _of_missing(film: FilmView, mark: Mark) -> list[str]:
    shot = film.shot(mark.asset_id)
    if shot is None or shot.number == len(film.shots):
        return []
    after = film.shots[shot.number]
    said: Iterable[str] = filter(None, (_nearness(shot, after), _gap(film, shot, after)))
    return [f"film: to the next shot {', '.join(said) or NOT_NOTED}"]


_LINES: Mapping[str, Callable[[FilmView, Mark], list[str]]] = {
    marks_of.PICTURE: _of_picture,
    marks_of.JOIN: _of_join,
    marks_of.GROUP: _of_group,
    marks_of.RAMP: _of_ramp,
    marks_of.MAP: _of_map,
    marks_of.TITLE: _of_title,
    marks_of.MUSIC: _of_music,
    marks_of.MISSING: _of_missing,
}
