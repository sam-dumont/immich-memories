"""Read the score ACE Music V1 Flash writes before a song: tempo, the metre of each bar, sections.

A Flash score is ABC notation: `M:`, `L:`, `Q:` and `K:` headers, then blocks of one line per
voice (`V: Vocal`, `V: Ins`), bars ended by `|`, `Zn` for n bars of rest and `% name` above the
first block of a section. Bars and sections are read exactly. The notes and chord symbols are read too, as when each
sounds and its pitch classes: what a song is listened for (`score_match`).

Anything that would make that placement a guess refuses the whole score: a repeat sign, a change
of tempo, a bar left open, or voices that count different bars.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_METRE = re.compile(r"(\d+)/(2|4|8|16)")
_TEMPO = re.compile(r"^Q:\s*(\d+)/(\d+)\s*=\s*(\d+(?:\.\d+)?)\s*$", re.MULTILINE)
_INLINE_METRE = re.compile(r"\[M:\s*(\d+)/(2|4|8|16)\s*\]")
# Chord names and annotations are quoted and may contain anything, bar signs included.
_QUOTED = re.compile(r'"[^"]*"|![^!|]*!')
_REST_BARS = re.compile(r"\s*(?:\[M:[^\]]*\]\s*)?[ZX](\d*)\s*")
_UNIT = re.compile(r"^L:\s*(\d+)/(\d+)\s*$", re.MULTILINE)
# A note or a rest: accidentals, letter, octave marks, length ("3", "3/2", "/"), tie.
_NOTE = re.compile(r"([_^=]*)([A-Ga-gz])([,']*)(\d*)(/*)(\d*)(-?)")
_INLINE_FIELD = re.compile(r"\[[A-Za-z]:[^\]]*\]")
_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_ORDER = "FCGDAEB"
# A chord's pitch classes above its root, by the symbol after the root.
_CHORDS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "m7": (0, 3, 7, 10)}
_CHORDS |= {"maj7": (0, 4, 7, 11), "sus4": (0, 5, 7), "7sus4": (0, 5, 7, 10), "6": (0, 4, 7, 9)}
_CHORDS |= {"m6": (0, 3, 7, 9), "sus2": (0, 2, 7), "dim": (0, 3, 6), "m7b5": (0, 3, 6, 10)}
_CHORD = re.compile(r"([A-G])([#b]?)([^/]*)(?:/([A-G])([#b]?))?")
# Where a quoted string stood in a bar, by its number: nothing a note could be read from.
_MARK = re.compile("\x01(\\d+)\x01")
_TOKEN = re.compile(_MARK.pattern + "|" + _NOTE.pattern)
# Sharps (negative: flats) in the key signature of each major and minor key.
_MAJOR = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6}
_MAJOR |= {"F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6}
_MINOR = {"A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5}
_MINOR |= {"D": -1, "G": -2, "C": -3, "F": -4, "Bb": -5, "Eb": -6}


@dataclass(frozen=True)
class Score:
    """A score's tempo in quarter notes a minute, each bar's metre, and its sections.

    A section is (name, its first bar, the bar after its last), bars counted from 0. A note is
    (quarter notes from the first bar line, pitch class from C), for every voice; a chord is
    (quarter notes, its pitch classes, its bass note's).
    """

    bpm: float
    metres: tuple[tuple[int, int], ...]
    sections: tuple[tuple[str, int, int], ...]
    notes: tuple[tuple[float, int], ...] = ()
    chords: tuple[tuple[float, tuple[int, ...], int], ...] = ()


def _pitch_class(letter: str, sign: str) -> int:
    return (_CLASS[letter] + {"#": 1, "b": -1}.get(sign, 0)) % 12


def _chord(symbol: str) -> tuple[tuple[int, ...], int] | None:
    """(pitch classes, bass) of a chord symbol, or None for anything else quoted."""
    found = _CHORD.fullmatch(symbol)
    if not found or found[3] not in _CHORDS:
        return None
    root = _pitch_class(found[1], found[2])
    classes = tuple((root + step) % 12 for step in _CHORDS[found[3]])
    return classes, _pitch_class(found[4], found[5]) if found[4] else root


def _key_signature(key: str) -> dict[str, int]:
    """The letters the key raises or lowers."""
    name = re.match(r"K:\s*([A-G][#b]?)\s*(\w*)", key)
    if not name:
        return {}
    minor = name[2].startswith("m") and not name[2].startswith("maj")
    count = (_MINOR if minor else _MAJOR).get(name[1], 0)
    if count >= 0:
        return dict.fromkeys(_SHARP_ORDER[:count], 1)
    return dict.fromkeys(_SHARP_ORDER[::-1][:-count], -1)


def _struck(
    letter: str,
    marks: str,
    octave: str,
    signature: dict[str, int],
    accidentals: dict[str, int],
) -> int:
    """A note's pitch class; a mark on it holds for that note's line to the end of the bar."""
    name = letter.upper()
    if marks:
        accidentals[letter + octave] = marks.count("^") - marks.count("_")
    return (_CLASS[name] + accidentals.get(letter + octave, signature.get(name, 0))) % 12


class _Voice:
    def __init__(self, metre: tuple[int, int]):
        self.metre = metre
        self.bars: list[tuple[int, int]] = []
        self.quarters = 0.0
        self.tied = False
        # Each bar's text, where it starts, its quoted strings set aside by number.
        self.written: list[tuple[float, str]] = []
        self.quoted: list[str] = []

    def heard(
        self, unit: float, signature: dict[str, int]
    ) -> tuple[list[tuple[float, int]], list[tuple[float, str]]]:
        """(quarter, pitch class) of each note struck, a tie's second half left out, and
        (quarter, text) of each quoted string.
        """
        struck, quoted = [], []
        for start, bar in self.written:
            at = 0.0
            accidentals: dict[str, int] = {}
            for found in _TOKEN.finditer(_INLINE_FIELD.sub("", bar)):
                mark, marks, letter, octave, top, slashes, bottom, tie = found.groups()
                if mark:
                    quoted.append((start + at, self.quoted[int(mark)]))
                    continue
                length = int(top or 1) / (int(bottom) if bottom else 2 ** len(slashes))
                if letter != "z":
                    pitch = _struck(letter, marks, octave, signature, accidentals)
                    if not self.tied:
                        struck.append((start + at, pitch))
                    self.tied = bool(tie)
                at += length * unit
        return struck, quoted

    def read(self, line: str) -> bool:
        """Count the bars of one line of music; False when they cannot be counted."""

        def set_aside(found: re.Match[str]) -> str:
            self.quoted.append(found[0].strip('"'))
            return f"\x01{len(self.quoted) - 1}\x01"

        music = _QUOTED.sub(set_aside, line).split("%")[0].replace("||", "|").replace("|]", "|")
        if ":|" in music or "|:" in music or "[Q:" in music or re.search(r"\|\s*\[?\d", music):
            return False
        *bars, rest = music.split("|")
        if rest.strip():
            return False
        for bar in bars:
            if change := _INLINE_METRE.search(bar):
                self.metre = (int(change[1]), int(change[2]))
            resting = _REST_BARS.fullmatch(_MARK.sub("", bar))
            count = int(resting[1] or 1) if resting else 1
            if not resting:
                self.written.append((self.quarters, bar))
            self.bars += [self.metre] * count
            self.quarters += count * self.metre[0] * 4 / self.metre[1]
        return True


def _read_body(body: str, metre: tuple[int, int]) -> tuple[list[_Voice], list] | None:
    voices: dict[str, _Voice] = {}
    marks: list[tuple[str, int]] = []
    name = ""
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("%"):
            written = max((len(v.bars) for v in voices.values()), default=0)
            marks.append((line.lstrip("% ").strip(), written))
        elif line.startswith("V:"):
            name = (line[2:].split() or [""])[0]
        elif line.startswith("M:"):
            change = _METRE.fullmatch(line[2:].strip())
            if not change:
                return None
            voices.setdefault(name, _Voice(metre)).metre = (int(change[1]), int(change[2]))
        elif not line or re.match(r"(?!Q:)[A-Za-z]:", line):
            continue
        # A tempo change inside the tune, or bars that cannot be counted.
        elif line.startswith("Q:") or not voices.setdefault(name, _Voice(metre)).read(line):
            return None
    return list(voices.values()), marks


def _sections(marks: list[tuple[str, int]], bars: int) -> tuple[tuple[str, int, int], ...]:
    """Each mark runs to the next; blocks carrying the same mark twice over are one section."""
    sections: list[tuple[str, int, int]] = []
    ends = [start for _, start in marks[1:]] + [bars]
    for (name, start), end in zip(marks, ends, strict=False):
        if not name or end <= start:
            continue
        if sections and sections[-1][0] == name and sections[-1][2] == start:
            sections[-1] = (name, sections[-1][1], end)
        else:
            sections.append((name, start, end))
    return tuple(sections)


def parse_score(text: str) -> Score | None:
    """The bars and sections of a score, or None when they cannot be read exactly."""
    header = re.search(r"^K:[^\n]*(?:\n|$)", text, re.MULTILINE)
    if header is None:
        return None
    head = text[: header.start()]
    metre = re.search(r"^M:\s*(\d+)/(2|4|8|16)\s*$", head, re.MULTILINE)
    tempo = _TEMPO.search(head)
    if not metre or not tempo or not int(tempo[2]) or not float(tempo[3]):
        return None
    read = _read_body(text[header.end() :], (int(metre[1]), int(metre[2])))
    if read is None:
        return None
    voices, marks = read
    if not voices or not voices[0].bars or any(v.bars != voices[0].bars for v in voices):
        return None
    bars = tuple(voices[0].bars)
    if not all(n for n, _ in bars):
        return None
    bpm = float(tempo[3]) * 4 * int(tempo[1]) / int(tempo[2])
    notes, chords = _heard(head, header[0], voices)
    return Score(bpm, bars, _sections(marks, len(bars)), notes, chords)


def _heard(
    head: str, key: str, voices: list[_Voice]
) -> tuple[tuple[tuple[float, int], ...], tuple[tuple[float, tuple[int, ...], int], ...]]:
    unit = _UNIT.search(head)
    if not unit or not int(unit[2]):
        return (), ()
    quarters = 4 * int(unit[1]) / int(unit[2])
    signature = _key_signature(key)
    notes: list[tuple[float, int]] = []
    chords: list[tuple[float, tuple[int, ...], int]] = []
    for voice in voices:
        struck, quoted = voice.heard(quarters, signature)
        notes += struck
        chords += [(at, *chord) for at, text in quoted if (chord := _chord(text))]
    return tuple(sorted(notes)), tuple(sorted(chords))
