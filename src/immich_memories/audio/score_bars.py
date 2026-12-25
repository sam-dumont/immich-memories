"""One bar of a score: read into notes and chords for the quiet part, and written back.

A bar with anything this cannot time (a tuplet, broken rhythm, notes struck together) reads as
None, and the caller falls back to a plain held note.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

_QUOTED = re.compile(r'"[^"]*"|![^!|]*!|\{[^}|]*\}')
_CHORD = re.compile(r'"[A-G][^"]*"')
_NOTE = re.compile(r"[_^=]*[A-Ga-g][,']*")
_TOKEN = re.compile(
    r'(?P<chord>"[A-G][^"]*")|(?P<skip>"[^"]*"|![^!]*!|\{[^}]*\}|[.~\s)-]|\((?!\d))'
    r"|(?P<name>[_^=]*[A-Ga-g][,']*|z)(?P<top>\d*)(?P<slash>/*)(?P<bottom>\d*)(?P<tie>-?)"
)


@dataclass(frozen=True)
class Event:
    """A note or a chord symbol, and where it falls in its bar in unit notes."""

    at: Fraction
    text: str
    length: Fraction = Fraction(0)
    tie: str = ""


def has_note(bar: str) -> bool:
    return bool(_NOTE.search(_QUOTED.sub("", bar)))


def first_note(bar: str) -> str:
    found = _NOTE.search(_QUOTED.sub("", bar))
    return found[0] if found else ""


def last_note(bar: str) -> str:
    found = _NOTE.findall(_QUOTED.sub("", bar))
    return found[-1] if found else ""


def chords(bar: str) -> list[str]:
    return _CHORD.findall(bar)


def chord_note(chord: str, like: str) -> str:
    """The chord's root, spelled so the key signature cannot change it, in the octave of ``like``."""
    root = chord[1]
    mark = {"#": "^", "b": "_"}.get(chord[2], "=")
    octave = like[1:] if (like := like.lstrip("_^=")) else ""
    return mark + (root.lower() if like[:1].islower() else root) + octave


def read_bar(bar: str) -> tuple[list[Event], list[Event]] | None:
    """(notes, chord symbols) of a bar, or None when it cannot be timed."""
    notes: list[Event] = []
    symbols: list[Event] = []
    marks: dict[str, str] = {}
    at, position = Fraction(0), 0
    for found in _TOKEN.finditer(bar):
        if found.start() != position:
            return None
        position = found.end()
        if found["chord"]:
            symbols.append(Event(at, found["chord"]))
        if not (name := found["name"]):
            continue
        under = 2 ** len(found["slash"])
        length = Fraction(int(found["top"] or 1), int(found["bottom"] or under))
        if name != "z":
            bare = name.lstrip("_^=")
            # A mark on an earlier note of the bar still holds once that note is dropped.
            mark = name[: len(name) - len(bare)] or marks.get(bare, "")
            marks[bare] = mark
            notes.append(Event(at, mark + bare, length, found["tie"]))
        at += length
    return (notes, symbols) if position == len(bar) else None


def _length(length: Fraction) -> str:
    top, bottom = length.numerator, length.denominator
    if bottom == 1:
        return "" if top == 1 else str(top)
    return f"{'' if top == 1 else top}/{bottom}"


def write_bar(notes: Sequence[Event], symbols: Sequence[Event], units: int) -> str:
    """A bar of ``units`` holding these notes and chords, rests in between."""
    events = sorted([*symbols, *notes], key=lambda e: (e.at, bool(e.length)))
    written, at = "", Fraction(0)
    for event in events:
        if event.at > at:
            written += "z" + _length(event.at - at)
            at = event.at
        written += event.text + (_length(event.length) + event.tie if event.length else "")
        at = max(at, event.at + event.length)
    if at < units:
        written += "z" + _length(units - at)
    return written
