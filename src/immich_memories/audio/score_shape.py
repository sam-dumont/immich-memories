"""Rearrange the score Flash wrote so the song follows the film (#3134).

The plan is in bars: intro, build, the peak where the film's biggest moment starts and an outro,
with a quiet part before the peak when the film is calm there, as long as that calm stretch.
`shape_score` rebuilds the score from Flash's own four-bar passages, using others before it repeats
one. A quiet bar is the first note of Flash's bar held for half of it, with the chord named once, and
the last one carries into the peak on Flash's own pickup or a held note. Flash then plays the result through its `score` option.

A score that cannot be rearranged without guessing comes back as it was, with the reason.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import starmap

from immich_memories.audio.abc_score import Score, parse_score
from immich_memories.audio.score_bars import (
    Event,
    chord_note,
    chords,
    first_note,
    has_note,
    last_note,
    read_bar,
    write_bar,
)

_PHRASE = 4
# Used when the film has no card to size the intro or the outro by.
_INTRO = 4
_LONG_OUTRO_BARS = 48
_MIN_CARD_BARS = 2
_MIN_BUILD = 4
_MIN_PEAK = 8
_MIN_QUIET = 2
# How a cell of the quiet part is written.
_QUIET = ("thin", "lead", "carry")
# The names written over each part, in the words Flash marks its own sections with.
_MARKS = {
    "intro": "intro",
    "build": "verse",
    "quiet": "breakdown",
    "peak": "chorus",
    "outro": "outro",
}
# Which of Flash's passages a part takes: each kind's handicap, in plays, the preferred first.
# The chorus is held back for the peak.
_PREFERS = {
    "intro": {"intro": 0, "body": 1, "peak": 2},
    "peak": {"peak": 0, "body": 1, "intro": 2},
    "build": {"body": 0, "intro": 0, "peak": 2},
    "quiet": {"body": 0, "intro": 0, "peak": 1},
}

_QUOTED = re.compile(r'"[^"]*"|![^!|]*!|\{[^}|]*\}')
_BAR = re.compile(r'((?:"[^"]*"|![^!|]*!|[^"|!])*)\|')
_REST_BARS = re.compile(r"\s*[ZX](\d*)\s*")
_SLUR_OPEN = re.compile(r"\((?!\d)")
_UNIT = re.compile(r"^L:\s*(\d+)/(\d+)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class FilmShape:
    """What the film asks of its song: how long it runs, where its biggest moment starts and how
    long the calm before it lasts (0: none). The intro and outro are its opening and ending cards
    (0: the film has none).
    """

    film_seconds: float
    moment_seconds: float
    quiet_seconds: float = 0.0
    intro_seconds: float = 0.0
    outro_seconds: float = 0.0


@dataclass(frozen=True)
class Part:
    role: str
    bars: int


@dataclass(frozen=True)
class Shaped:
    """The score to play. ``reason`` says why it is Flash's own; empty when it was shaped."""

    score: str
    plan: tuple[Part, ...]
    reason: str = ""


class _Unsafe(Exception):
    """The score would have to be guessed at to be rearranged; the message says why."""


@dataclass(frozen=True)
class _Tune:
    head: str
    units: int
    # Voice name -> its bars' text, without the bar lines.
    voices: dict[str, list[str]]
    sections: list[str]

    @property
    def lead(self) -> str:
        """The voice that carries the tune: the one with the most notes."""
        return max(
            self.voices,
            key=lambda v: sum(has_note(bar) for bar in self.voices[v]),
        )

    def sounding(self, source: int) -> str | None:
        """The voice with a note in this bar, the lead first; None when Flash left it silent."""
        order = [self.lead, *(v for v in self.voices if v != self.lead)]
        return next((v for v in order if has_note(self.voices[v][source])), None)


@dataclass(frozen=True)
class _Cell:
    """One bar of the new score: which of Flash's bars it comes from, and what is done to it."""

    source: int
    treatment: str = ""
    states_chord: bool = False


def _quiet_bars(seconds: float, bar_seconds: float, room: int) -> int:
    """The calm stretch in whole bars, a whole phrase when it is a bar off one."""
    exact = seconds / bar_seconds
    phrases = _PHRASE * round(exact / _PHRASE)
    bars = min(phrases if phrases and abs(phrases - exact) <= 1 else round(exact), room)
    return bars if bars >= _MIN_QUIET else 0


def plan_bars(shape: FilmShape, bar_seconds: float) -> tuple[Part, ...]:
    """The film in bars, or nothing when its moment leaves no room for a build and a peak."""
    total = math.ceil(shape.film_seconds / bar_seconds - 1e-6)
    moment = round(shape.moment_seconds / bar_seconds)

    def card(seconds: float, otherwise: int) -> int:
        return max(_MIN_CARD_BARS, round(seconds / bar_seconds)) if seconds else otherwise

    intro = card(shape.intro_seconds, _INTRO)
    outro = card(shape.outro_seconds, 8 if total >= _LONG_OUTRO_BARS else 4)
    room, peak = moment - intro - _MIN_BUILD, total - moment - outro
    if room < 0 or peak < _MIN_PEAK:
        return ()
    quiet = _quiet_bars(shape.quiet_seconds, bar_seconds, room)
    lengths = (intro, moment - intro - quiet, quiet, peak, outro)
    return tuple(starmap(Part, ((r, n) for r, n in zip(_MARKS, lengths, strict=True) if n)))


def shape_for_film(score: str, shape: FilmShape) -> Shaped:
    """``score`` arranged for this film, sized at the score's own tempo."""
    read = parse_score(score)
    if read is None:
        return Shaped(score, (), "the score cannot be read exactly")
    count, unit = read.metres[0]
    plan = plan_bars(shape, count * 4 / unit * 60 / read.bpm)
    if not plan:
        return Shaped(score, (), "no room for a build and a peak around the biggest moment")
    return shape_score(score, plan)


def shape_score(score: str, plan: Sequence[Part]) -> Shaped:
    """``score`` with the planned bars, or the original and why it was left alone."""
    plan = tuple(plan)
    read = parse_score(score)
    try:
        if read is None:
            raise _Unsafe("the score cannot be read exactly")
        tune = _read(score, read)
        shaped = _render(tune, plan, _arrange(tune, plan))
    except _Unsafe as why:
        return Shaped(score, plan, str(why))
    written = parse_score(shaped)
    if (
        written is None
        or len(written.metres) != sum(part.bars for part in plan)
        or set(written.metres) != set(read.metres)
        or written.bpm != read.bpm
    ):
        return Shaped(score, plan, "the rearranged score did not read back as planned")
    return Shaped(shaped, plan)


def _units_per_bar(head: str, metre: tuple[int, int]) -> int:
    unit = _UNIT.search(head)
    if not unit:
        raise _Unsafe("the score gives no unit note length")
    units, rest = divmod(metre[0] * int(unit[2]), metre[1] * int(unit[1]))
    if rest or units < 2:
        raise _Unsafe("a bar is not a whole number of unit notes")
    return units


def _line_bars(line: str) -> list[str]:
    music = line.split("%")[0].replace("||", "|").replace("|]", "|")
    bars: list[str] = []
    for bar in _BAR.findall(music):
        bare = _QUOTED.sub("", bar)
        if "[K:" in bare or "[M:" in bare or "[L:" in bare:
            raise _Unsafe("the score changes key, metre or unit partway")
        if len(_SLUR_OPEN.findall(bare)) != bare.count(")"):
            raise _Unsafe("a slur runs over a bar line")
        resting = _REST_BARS.fullmatch(bar)
        bars += ["Z"] * int(resting[1] or 1) if resting else [bar.strip()]
    return bars


def _read(score: str, read: Score) -> _Tune:
    if len(set(read.metres)) > 1:
        raise _Unsafe("the score changes metre")
    header = re.search(r"^K:[^\n]*\n", score, re.MULTILINE)
    if header is None:
        raise _Unsafe("the score has no body")
    voices: dict[str, list[str]] = {}
    marks: dict[str, list[str]] = {}
    voice, section = "", ""
    for line in filter(None, map(str.strip, score[header.end() :].splitlines())):
        if line.startswith("%"):
            section = line.lstrip("% ").strip().lower()
        elif line.startswith("V:"):
            voice = (line[2:].split() or [""])[0]
        elif line.startswith("M:"):
            continue
        elif re.match(r"[A-Za-z]:", line):
            raise _Unsafe("the score has lyrics or fields between its bars")
        else:
            bars = _line_bars(line)
            voices.setdefault(voice, []).extend(bars)
            marks.setdefault(voice, []).extend([section] * len(bars))
    if not voices or {len(bars) for bars in voices.values()} != {len(read.metres)}:
        raise _Unsafe("the voices do not count the same bars")
    head = score[: header.end()]
    units = _units_per_bar(head, read.metres[0])
    return _Tune(head, units, voices, next(iter(marks.values())))


def _kind(section: str) -> str:
    if any(word in section for word in ("chorus", "drop", "hook")):
        return "peak"
    return next((word for word in ("intro", "outro") if word in section), "body")


def _phrases(tune: _Tune) -> list[tuple[str, tuple[int, ...]]]:
    """Flash's four-bar passages: (what part of its song, its bars). Its silent bars are left
    out, or a rest from the top of the song would open a hole in the middle of it.
    """
    found: list[tuple[str, tuple[int, ...]]] = []
    sections, start = tune.sections, 0
    for bar in range(1, len(sections) + 1):
        if bar < len(sections) and sections[bar] == sections[start]:
            continue
        sounding = [i for i in range(start, bar) if tune.sounding(i) is not None]
        found += [
            (_kind(sections[start]), tuple(sounding[i : i + _PHRASE]))
            for i in range(0, len(sounding) - _PHRASE + 1, _PHRASE)
        ]
        start = bar
    if len(found) < 2:
        raise _Unsafe("the score is too short to rearrange")
    return found


class _Picker:
    """Hands out passages: the least played first, and never the same one twice running.

    Two passages with the same bars are the same passage, wherever Flash wrote them.
    """

    def __init__(self, tune: _Tune):
        self.phrases = _phrases(tune)
        self.content = {
            bars: tuple(voice[i].rstrip("- ") for voice in tune.voices.values() for i in bars)
            for _, bars in self.phrases
        }
        self.played: Counter[tuple[str, ...]] = Counter()
        self.last: tuple[str, ...] = ()

    def _next(self, role: str) -> tuple[int, ...]:
        handicap = _PREFERS[role]
        choices = [c for c in self.phrases if c[0] in handicap]
        # A score that is all ending still has to give the film something.
        choices = choices or self.phrases
        fresh = [c for c in choices if self.content[c[1]] != self.last] or choices
        order = list(handicap)
        return min(
            fresh,
            key=lambda c: (
                self.played[self.content[c[1]]] + handicap.get(c[0], 0),
                order.index(c[0]) if c[0] in order else len(order),
            ),
        )[1]

    def cells(self, role: str, bars: int) -> list[_Cell]:
        cells: list[_Cell] = []
        while len(cells) < bars:
            sources = self._next(role)
            content = self.content[sources]
            again = self.played[content]
            phrase = [_Cell(i) for i in sources[: bars - len(cells)]]
            # Heard before: the turn holds a note, then rests, so it is not the same passage.
            if again and len(phrase) == _PHRASE:
                phrase[-1] = _Cell(phrase[-1].source, "held" if again % 2 else "rest")
            cells += phrase
            self.played[content] += 1
            self.last = content
        return cells


def _arrange(tune: _Tune, plan: tuple[Part, ...]) -> dict[str, list[_Cell]]:
    picker = _Picker(tune)
    total = len(tune.sections)
    lengths = {part.role: part.bars for part in plan}
    if lengths.get("outro", 0) > total:
        raise _Unsafe("the score is too short to rearrange")
    cells: dict[str, list[_Cell]] = {}
    # The intro and the peak choose first, so the chorus is kept for the peak.
    for role in ("intro", "peak", "build", "quiet"):
        if role in lengths:
            cells[role] = picker.cells(role, lengths[role])
    if "quiet" in cells:
        quiet = [_Cell(cell.source, "thin") for cell in cells["quiet"]]
        # The last bar is the one Flash wrote before the peak's passage, when it wrote one.
        opens = cells["peak"][0].source
        lead = _Cell(opens - 1, "lead") if opens else _Cell(quiet[-1].source, "carry")
        cells["quiet"] = [_Cell(quiet[0].source, "thin", states_chord=True), *quiet[1:-1], lead]
    if "outro" in lengths:
        cells["outro"] = [_Cell(i) for i in range(total - lengths["outro"], total)]
    return cells


def _chord_before(bars: Sequence[str], source: int) -> str:
    return next((found[-1] for bar in reversed(bars[:source]) if (found := chords(bar))), "")


def _note_at(bars: Sequence[str], source: int) -> str:
    """The first note of the bar, or the last one heard before it."""
    if found := first_note(bars[source]):
        return found
    return next((note for bar in reversed(bars[:source]) if (note := last_note(bar))), "C")


def _held(tune: _Tune, voice: str, source: int) -> str:
    """A note of the chord, or of the bar where the score names no chord."""
    note = _note_at(tune.voices[voice], source)
    # The chord may be written under another voice than the tune's.
    named = (_chord_before(bars, source + 1) for bars in tune.voices.values())
    chord = next((found for found in named if found), "")
    return chord_note(chord, note) if chord else note


def _quiet_bar(tune: _Tune, voice: str, cell: _Cell) -> str:
    """One half-bar note, or the bar that leads into the peak. One voice plays; only the first
    quiet bar names its chord, so the accompaniment is not asked for bar after bar.
    """
    bars, units = tune.voices[voice], tune.units
    speaker = tune.sounding(cell.source) or tune.lead
    if cell.treatment != "thin":
        # Any voice with a pickup plays it; failing that the tune holds a note of the chord.
        speaker = next(
            (v for v in tune.voices if _pickup(tune.voices[v][cell.source], units / 2)), speaker
        )
    bar = bars[cell.source]
    symbols: list[Event] = []
    if cell.states_chord:
        read = read_bar(bar)
        symbols = read[1] if read else [Event(Fraction(0), chord) for chord in chords(bar)[:1]]
        if (not symbols or symbols[0].at) and (before := _chord_before(bars, cell.source)):
            symbols = [Event(Fraction(0), before), *symbols]
    if voice != speaker:
        return write_bar((), symbols, units)
    if cell.treatment == "thin":
        note = Event(Fraction(0), _note_at(bars, cell.source), Fraction(units // 2))
        return write_bar([note], symbols, units)
    pickup = _pickup(bar, units / 2) if cell.treatment == "lead" else []
    start = pickup[0].at if pickup else Fraction(units)
    held = Event(Fraction(0), _held(tune, voice, cell.source), start)
    return write_bar([held, *pickup], symbols, units)


def _pickup(bar: str, after: float) -> list[Event]:
    read = read_bar(bar)
    return [note for note in read[0] if note.at >= after] if read else []


def _bar(tune: _Tune, voice: str, cell: _Cell) -> str:
    if cell.treatment in _QUIET:
        return _quiet_bar(tune, voice, cell)
    bars, units = tune.voices[voice], tune.units
    if voice == tune.lead and cell.treatment:
        others = any(has_note(tune.voices[v][cell.source]) for v in tune.voices if v != voice)
        if cell.treatment == "rest" and others:
            return f"z{units}"
        own = chords(bars[cell.source])
        chord = own[0] if own else _chord_before(bars, cell.source)
        # With no other voice to carry the bar, the rest takes only its second half.
        half = units // 2 if cell.treatment == "rest" else units
        note = f"{chord}{_note_at(bars, cell.source)}{half}"
        return note if half == units else f"{note}z{units - half}"
    return bars[cell.source]


def _placed(tune: _Tune, voice: str, cells: Sequence[_Cell], index: int, text: str) -> str:
    """Out of its old place, or coming out of the quiet part, a bar says which chord it is played
    over.
    """
    source = cells[index].source
    after_quiet = index > 0 and cells[index - 1].treatment in _QUIET
    moved = index == 0 or cells[index - 1].source != source - 1
    if not (moved or after_quiet) or text.startswith('"'):
        return text
    chord = _chord_before(tune.voices[voice], source)
    if text != "Z":
        return chord + text
    return f"{chord}z{tune.units}" if after_quiet and chord else text


def _voice_bars(tune: _Tune, voice: str, cells: Sequence[_Cell]) -> list[str]:
    written: list[str] = []
    for index, cell in enumerate(cells):
        text = _bar(tune, voice, cell)
        if not cell.treatment:
            text = _placed(tune, voice, cells, index, text)
        # A tie only holds into the bar that followed it.
        after = cells[index + 1] if index + 1 < len(cells) else None
        ties = after is not None and after.source == cell.source + 1 and not after.treatment
        if not ties or cell.treatment == "thin":
            text = text.rstrip("- ")
        written.append(text)
    return written


def _render(tune: _Tune, plan: tuple[Part, ...], cells: dict[str, list[_Cell]]) -> str:
    order = [cell for part in plan for cell in cells[part.role]]
    voices = {voice: _voice_bars(tune, voice, order) for voice in tune.voices}
    lines, start = [tune.head.rstrip("\n")], 0
    for part in plan:
        lines.append(f"% {_MARKS[part.role]}")
        end = start + part.bars
        for first in range(start, end, _PHRASE):
            for voice, bars in voices.items():
                if voice:
                    lines.append(f"V: {voice}")
                lines.append("".join(f"{bar}|" for bar in bars[first : min(first + _PHRASE, end)]))
        start = end
    return "\n".join(lines) + "\n"
