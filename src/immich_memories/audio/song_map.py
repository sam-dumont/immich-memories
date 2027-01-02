"""Where a song's beats, bars and sections fall, in seconds of its audio file.

Every time comes from the audio. The beats are those of the beat reader (`beat_grid`,
`steady_beat`), which follows the tempo the song really plays. Which of them opens a bar comes
from the score Flash wrote: the song is listened to for its notes (`score_match`), because the
audio opens partway into the score's first bar. The score then says where its sections change.

A score is used only when the song plays it: the same tempo (or half or double it, since the
reader hears beats from 80 to 160), its notes at one place in the bar all through, and a beat
there (a written beat: a reader at half tempo hears every other one). Otherwise the map is the
measured beats alone, with no bars or sections, and the evidence says why.

Notes that fit the same way whole bars apart settle the bar lines but not which bar is which:
the map then has bars, ``bars_numbered`` false, and no sections. Where the notes put the bar line
between the reader's beats and the kick comes in far harder on theirs, the beats move to them.

Where the reader hears no clear beat, its grid is used only if the score's notes bear it out
strongly, and ``beats_from`` says so; without that there is no map. ``downbeat_confirmed`` says
the kick drum comes in on the same bar line the score's notes point to.

A section is ``confirmed`` when its notes are heard where the map puts it; Flash sometimes plays
a bar more or less than it wrote, and a confirmed section has moved with it. It does not say the
change is one a listener would notice.

The map is plain data (`dataclasses.asdict`), the shape a library track's map can ship in.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.audio.abc_score import Score, parse_score
from immich_memories.audio.audio_decode import decode_mono_float
from immich_memories.audio.audio_hops import HOPS_PER_SECOND, RATE
from immich_memories.audio.beat_grid import attack_envelope, beats_in
from immich_memories.audio.score_match import (
    AGREES,
    STANDS_OUT,
    Match,
    kick_agrees,
    kick_prefers,
    match_score,
)
from immich_memories.audio.steady_beat import beat_grid_of

logger = logging.getLogger(__name__)

# One frame of a 30 fps film: a bar line closer than this to the end is not a bar.
_FRAME = 1 / 30
# How far the song's tempo may sit from the score's. Real takes measured within 0.4 %.
_TEMPO_TOLERANCE = 0.03
# The beat reader's beats in one written beat: it hears 80 to 160 a minute.
_HEARD_AS = (0.5, 1.0, 2.0)
# How far the score's bar line may sit from a beat, in beats. Real takes measured within 0.1.
_ON_A_BEAT = 0.25
# Two places nearly as good: the chords may settle it, above this and with every stretch agreeing.
_NEARLY_STANDS_OUT = 1.05
_SURE_AGREES = 0.9
# Sound below this share of the loudest sample holds no beat.
_SILENT = 0.01


@dataclass(frozen=True)
class Bar:
    """A bar of the song: its number, where it starts and its metre ("4/4").

    Bars are counted in the audio from the score's first one, which starts before the file does
    (its ``downbeat`` is 0). In a map without ``bars_numbered`` they are counted from the first
    bar line of the audio, which need not be the score's bar 1.
    """

    number: int
    downbeat: float
    metre: str


@dataclass(frozen=True)
class Section:
    """A named stretch of the song, as the score marks it ("intro", "chorus")."""

    name: str
    start: float
    end: float
    confirmed: bool


@dataclass(frozen=True)
class SongMap:
    """A song's map. ``source`` is "score", or "measured" for beats read from the audio alone.

    ``beats`` are those heard clearly and ``tempo`` is how many of them go by a minute. A
    measured map has no metre, bars or sections. ``beats_from`` is "audio", or "score" for beats
    the score placed: too faint to hear, or heard half a beat off. The kick can confirm the
    bar lines (``downbeat_confirmed``) or the notes can place them alone (``notes_settle_bar``).
    """

    source: str
    tempo: float
    metre: str | None
    beats: tuple[float, ...]
    bars: tuple[Bar, ...] = ()
    sections: tuple[Section, ...] = ()
    beats_from: str = "audio"
    downbeat_confirmed: bool = False
    bars_numbered: bool = False
    notes_settle_bar: bool = False


def _beat_quarters(metre: tuple[int, int]) -> float:
    """The length of one beat in quarter notes: 6/8, 9/8 and 12/8 beat in dotted quarters."""
    count, unit = metre
    if unit == 8 and count % 3 == 0:
        return 1.5
    return 4 / unit


@dataclass(frozen=True)
class _Heard:
    """The beat reader's whole grid, in seconds, heard or not."""

    beats: np.ndarray
    period: float
    downbeat: int = 0

    def at(self, places: np.ndarray) -> np.ndarray:
        """The time of places counted in beats of the grid, which runs on past both ends."""
        far = 1e5
        known = np.concatenate([[-far], np.arange(self.beats.size), [self.beats.size - 1 + far]])
        first, last = self.beats[0], self.beats[-1]
        times = np.concatenate(
            [[first - far * self.period], self.beats, [last + far * self.period]]
        )
        return np.interp(places, known, times)

    @property
    def start(self) -> float:
        """The place of the audio's first sample."""
        return float(-self.beats[0] / self.period)


def _heard(mono: np.ndarray) -> _Heard:
    grid = beat_grid_of(mono, attack_envelope(mono))
    return _Heard(grid.beats / HOPS_PER_SECOND, grid.period / HOPS_PER_SECOND, grid.downbeat)


@dataclass(frozen=True)
class _Laid:
    """A score laid on a song: the grid place of its first bar line, a bar's length and a
    written beat's (both in grid beats; a written beat counts as one grid beat at most).

    ``moved`` is how far the grid was shifted to meet the score, in its own beats.
    """

    heard: _Heard
    first: float
    bar: float
    match: Match
    step: float
    numbered: bool
    moved: float
    notes_settle_bar: bool

    def time(self, bar: int) -> float:
        return float(self.heard.at(np.array(self.first + bar * self.bar)))


def _borne_out(match: Match, beat_heard: bool) -> bool:
    """Whether the notes say where the score's bars fall, surely enough."""
    sure = match.agrees >= _SURE_AGREES
    if not beat_heard:
        return sure and match.stands_out >= STANDS_OUT
    tie_settled = sure and match.chords_agree and match.stands_out >= _NEARLY_STANDS_OUT
    return match.agrees >= AGREES and (match.stands_out >= STANDS_OUT or tie_settled)


def _sure(match: Match) -> bool:
    return match.agrees >= _SURE_AGREES and match.stands_out >= STANDS_OUT


def _moved_onto(
    heard: _Heard, mono: np.ndarray, second: float, step: float
) -> tuple[_Heard, float] | None:
    """The grid shifted so ``second`` is one of its written beats, if the kick says so."""
    off = (second / step - round(second / step)) * step
    theirs = np.arange((round(second / step) * step) % step, heard.beats.size - 1, step)
    if not kick_prefers(mono, heard.at(theirs + off), heard.at(theirs)):
        return None
    shifted = heard.at(np.arange(heard.beats.size) + off)
    return _Heard(shifted, heard.period, heard.downbeat), off


def _lay_over(
    score: Score, heard: _Heard, mono: np.ndarray, *, beat_heard: bool = True
) -> tuple[_Laid | None, dict[str, Any]]:
    """``score`` on the song's beats, or why it does not fit."""
    written = score.bpm / _beat_quarters(score.metres[0])
    tempo = 60 / heard.period
    times = min(_HEARD_AS, key=lambda each: abs(math.log(tempo / (written * each))))
    checked: dict[str, Any] = {"score_tempo": score.bpm, "beats_per_written_beat": times}
    if abs(tempo / (written * times) - 1) > _TEMPO_TOLERANCE:
        return None, checked | {"reason": "the score's tempo is not the song's"}
    if len(set(score.metres)) > 1:
        return None, checked | {"reason": "the score changes metre"}
    per_quarter = times / _beat_quarters(score.metres[0])
    match = match_score(mono, score, lambda at: heard.at(heard.start + at * per_quarter))
    if match is None:
        return None, checked | {"reason": "the score has too few notes to place it by"}
    checked |= {
        "opens_on_quarter": round(match.opens_on, 2),
        "stands_out": round(match.stands_out, 2),
        "bar_stands_out": round(match.bar_stands_out, 2),
        "agrees": round(match.agrees, 2),
    }
    numbered = _borne_out(match, beat_heard)
    notes_settle_bar = match.agrees >= _SURE_AGREES and match.bar_stands_out >= STANDS_OUT
    in_bar = beat_heard and notes_settle_bar
    if not numbered and not in_bar:
        reason = "the song does not play the score's notes"
        if match.agrees >= AGREES:
            reason = "the score's notes do not settle where its bars fall"
        return None, checked | {"reason": reason}
    count, unit = score.metres[0]
    quarters = count * 4 / unit
    opens_on = match.opens_on
    if not numbered:
        # Which bar it is stays open: take the opening nearest the score's first bar line.
        opens_on = (opens_on + quarters / 2) % quarters - quarters / 2
    # The score's second bar line: the first one the audio can hold.
    second = heard.start + (quarters - opens_on) * per_quarter
    step, moved = min(times, 1.0), 0.0
    if abs(second / step - round(second / step)) > _ON_A_BEAT:
        onto = _moved_onto(heard, mono, second, step) if _sure(match) else None
        if not onto:
            reason = "the score's bar line falls between the song's beats"
            return None, checked | {"reason": reason}
        heard, moved = onto
        second -= moved
    bar = quarters * per_quarter
    first = round(second / step) * step - bar
    laid = _Laid(heard, first, bar, match, step, numbered, moved, notes_settle_bar)
    return laid, checked | {"reason": ""}


def _bars_and_sections(
    score: Score, laid: _Laid, duration: float
) -> tuple[tuple[Bar, ...], tuple[Section, ...]]:
    """The song's bars and the score's sections in seconds, up to the end of the audio."""

    def at(bar: int) -> float:
        return round(min(max(laid.time(bar), 0.0), duration), 4)

    count, unit = score.metres[0]
    metre = f"{count}/{unit}"
    if not laid.numbered:
        most = int((laid.heard.beats.size + laid.bar) // laid.bar) + 2
        return tuple(
            Bar(index + 1, at(index), metre)
            for index in range(most)
            if at(index) < duration - _FRAME
        ), ()
    slip = 0
    starts: list[tuple[str, int, bool]] = []
    for (name, first, _), found in zip(score.sections, laid.match.slips, strict=True):
        slip = slip if found is None else found
        place = max(first + slip, starts[-1][1] + 1) if starts else max(first + slip, 0)
        starts.append((name, place, found is not None))
    last = len(score.metres) + slip
    bars = tuple(
        Bar(index + 1, at(index), metre) for index in range(last) if at(index) < duration - _FRAME
    )
    ends = [place for _, place, _ in starts[1:]] + [last]
    sections = tuple(
        Section(name, at(place), at(end), confirmed)
        for (name, place, confirmed), end in zip(starts, ends, strict=True)
        if at(place) < duration - _FRAME
    )
    return bars, sections


def _read_score(path: Path | None) -> tuple[Score | None, str]:
    """The score at ``path``, or why there is none."""
    if path is None or not path.is_file():
        return None, "no score"
    try:
        score = parse_score(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        score = None
    return score, "" if score else "unreadable score"


def _downbeat_confirmed(mono: np.ndarray, laid: _Laid) -> bool:
    """Whether the kick comes in on the score's bar line rather than another beat of the bar."""
    count = max(1, round(laid.bar / laid.step))
    bars = int((laid.heard.beats.size - laid.first) // laid.bar)
    beats = np.arange(count)[None, :] * laid.step
    places = laid.first + np.arange(bars)[:, None] * laid.bar + beats
    return bars > 0 and kick_agrees(mono, laid.heard.at(places))


def _downbeats_heard_share(bars: tuple[Bar, ...], heard: _Heard) -> float:
    """How often the reader placed a bar line within a frame of the score, before any move."""
    lines = np.array([bar.downbeat for bar in bars if bar.downbeat > 0])
    if not lines.size:
        return 0.0
    downbeats = heard.beats[heard.downbeat :: 4]
    left = np.searchsorted(downbeats, lines - _FRAME)
    right = np.searchsorted(downbeats, lines + _FRAME, side="right")
    return float(np.mean(right > left))


def _within_the_sound(mono: np.ndarray, beats: np.ndarray) -> tuple[float, ...]:
    """The grid's beats that fall where the audio is not silent."""
    loud = np.flatnonzero(np.abs(mono) > _SILENT * np.abs(mono).max()) / RATE
    inside = beats[(beats >= loud[0] - 0.02) & (beats <= loud[-1])]
    return tuple(round(float(beat), 4) for beat in inside)


def _scored(
    score: Score, mono: np.ndarray, beats: tuple[float, ...]
) -> tuple[SongMap | None, dict[str, Any]]:
    """The map the score gives, or None with why. No ``beats`` heard: the score must supply them."""
    heard = _heard(mono)
    laid, checked = _lay_over(score, heard, mono, beat_heard=bool(beats))
    if not laid:
        return None, checked
    beats_from = "audio" if beats and not laid.moved else "score"
    if not beats:
        beats = _within_the_sound(mono, laid.heard.beats)
    elif laid.moved:
        places = np.interp(beats, heard.beats, np.arange(heard.beats.size))
        beats = _within_the_sound(mono, heard.at(places + laid.moved))
    bars, sections = _bars_and_sections(score, laid, mono.size / RATE)
    found = SongMap(
        "score",
        round(60 / heard.period, 2),
        bars[0].metre if bars else None,
        beats,
        bars,
        sections,
        beats_from,
        _downbeat_confirmed(mono, laid),
        laid.numbered,
        laid.notes_settle_bar,
    )
    return found, checked | {
        "beats_from": found.beats_from,
        "downbeat_confirmed": found.downbeat_confirmed,
        "downbeats_heard_share": _downbeats_heard_share(bars, heard),
        "bars_numbered": found.bars_numbered,
    }


def build_song_map(
    audio: Path, score_path: Path | None, *, looped: bool = False
) -> tuple[SongMap | None, dict[str, Any]]:
    """The map of ``audio`` and the evidence for it: what was checked, or why it is less.

    ``looped`` says the audio plays its song again.
    """
    mono = decode_mono_float(audio, RATE)
    if mono is None:
        return None, {"source": None, "reason": "unreadable audio"}
    beats, period = beats_in(mono)
    heard = tuple(round(beat, 4) for beat in beats)
    evidence: dict[str, Any] = {"audio_seconds": round(mono.size / RATE, 3)}
    score, reason = _read_score(score_path)
    if looped:
        score, reason = None, "the song loops: its score covers only the first pass"
    # A grid needs as much sound as the beat reader asks for.
    if score and mono.size >= 8 * RATE and mono.any():
        found, checked = _scored(score, mono, heard)
        evidence |= checked
        reason = checked["reason"]
        if found:
            return found, evidence | {"source": "score", "tempo": found.tempo}
    if not heard:
        reason = "no clear beat in the audio"
        if mono.size >= 8 * RATE and mono.any():
            reason += ": " + beat_grid_of(mono, attack_envelope(mono)).reason
        return None, evidence | {"source": None, "reason": reason}
    measured = SongMap("measured", round(60 / period, 2), None, heard)
    return measured, evidence | {"source": "measured", "tempo": measured.tempo, "reason": reason}


def record_song_map(
    audio: Path,
    score_path: Path | None,
    destination: Path,
    *,
    looped: bool = False,
) -> None:
    """Write the song's map and its evidence beside the music. Never raises."""
    try:
        found, evidence = build_song_map(audio, score_path, looped=looped)
        record = {
            "audio": audio.name,
            "score": score_path.name if score_path else None,
            "map": asdict(found) if found else None,
            "evidence": evidence,
        }
        destination.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        logger.info("Song map: %s %s", evidence["source"] or "none", evidence["reason"])
    except Exception as error:
        # WHY broad: the map is a by-product; no way of failing to make it may cost the music.
        logger.warning("No song map (%s)", type(error).__name__)


def _record_of(audio: Path) -> tuple[Path | None, dict[str, Any]]:
    """What was recorded beside ``audio`` about it, and where."""
    for path in sorted(audio.parent.glob("song_map_v*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["audio"] == audio.name:
                return path, record
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("Unreadable song map; the cuts follow the beat alone")
    return None, {}


def note_quiet(audio: Path, stretches: Sequence[tuple[float, float]]) -> None:
    """Keep the quiet stretches in the song's record, even those already quiet enough."""
    path, record = _record_of(audio)
    if path is None or ("quiet" in record and quiet_stretches(audio) == tuple(stretches)):
        return
    try:
        record["quiet"] = stretches
        path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    except OSError:
        logger.warning("Could not save quiet stretches in the song map")


def quiet_stretches(audio: Path) -> tuple[tuple[float, float], ...]:
    """The quiet stretches in seconds of the finished song."""
    _, record = _record_of(audio)
    try:
        return tuple((float(start), float(end)) for start, end in record.get("quiet", ()))
    except (ValueError, TypeError, OverflowError):
        return ()


def _confirmed_map(audio: Path) -> dict[str, Any] | None:
    _, record = _record_of(audio)
    mapped = record.get("map")
    if isinstance(mapped, dict) and (
        mapped.get("downbeat_confirmed") or mapped.get("notes_settle_bar")
    ):
        return mapped
    return None


def mapped_beats(audio: Path) -> tuple[tuple[float, ...], float] | None:
    """The score map's beats and their period when the kick or the notes settle the bar."""
    mapped = _confirmed_map(audio)
    if not mapped or mapped.get("source") != "score":
        return None
    try:
        return tuple(float(beat) for beat in mapped["beats"]), 60 / float(mapped["tempo"])
    except (ValueError, KeyError, TypeError, ZeroDivisionError):
        logger.warning("Unreadable song map; the cuts follow the beat alone")
        return None


def confirmed_bar_lines(audio: Path) -> tuple[float, ...]:
    """The map's bar lines when the kick or the notes settle where the bar starts."""
    try:
        mapped = _confirmed_map(audio)
        if not mapped:
            return ()
        # A bar line before the file opens is held at 0: there is none to cut on there.
        return tuple(float(bar["downbeat"]) for bar in mapped["bars"] if bar["downbeat"] > 0)
    except (ValueError, KeyError, TypeError):
        logger.warning("Unreadable song map; the cuts follow the beat alone")
        return ()


# How far a section may start from the planned moment and still be the one asked for.
_CHORUS_NEAR_SECONDS = 8.0


def song_peak(audio: Path, planned: float) -> float | None:
    """The second ``audio`` reaches its peak: the start of the confirmed chorus nearest the
    ``planned`` moment, or None."""
    return nearest_section(_confirmed_starts(audio, chorus_only=True), planned)


def section_start(audio: Path, planned: float) -> float | None:
    """The nearest confirmed section start within eight seconds of the plan, if any."""
    return nearest_section(_confirmed_starts(audio, chorus_only=False), planned)


def section_starts(audio: Path) -> tuple[float, ...]:
    """Confirmed changes of section, excluding the opening of the song."""
    return tuple(start for start in _confirmed_starts(audio, chorus_only=False) if start > 0)


def _confirmed_sections(audio: Path, *, chorus_only: bool) -> Iterable[dict[str, Any]]:
    _, record = _record_of(audio)
    return (
        section
        for section in (record.get("map") or {}).get("sections") or ()
        if section["confirmed"] and (not chorus_only or "chorus" in section["name"].lower())
    )


def _confirmed_starts(audio: Path, *, chorus_only: bool) -> tuple[float, ...]:
    try:
        return tuple(
            float(section["start"])
            for section in _confirmed_sections(audio, chorus_only=chorus_only)
        )
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        logger.warning("Unreadable song map; no section is read from it")
        return ()


def choruses(audio: Path) -> tuple[tuple[float, float], ...]:
    """The confirmed choruses in seconds of the finished song."""
    try:
        return tuple(
            (float(section["start"]), float(section["end"]))
            for section in _confirmed_sections(audio, chorus_only=True)
        )
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        logger.warning("Unreadable song map; no section is read from it")
        return ()


def nearest_section(starts: Iterable[float], planned: float) -> float | None:
    """The nearest available section start within eight seconds of the plan, if any."""
    near = [start for start in starts if abs(start - planned) <= _CHORUS_NEAR_SECONDS]
    return min(near, key=lambda start: abs(start - planned), default=None)
