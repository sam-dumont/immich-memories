"""Where the quiet part of a shaped song landed, read from its audio.

A plan in bars says that a quiet part was written, how long it is and roughly where. The question
is where it landed, so the drop looked for is held over the planned length, near the planned place,
against the bars on both sides. It shows either in the band of the tune and chords (the bass may
play on) or in the level of the whole song. On 27 songs nobody shaped, 1 asking in 100 finds such
a drop. A shallower quiet part is recorded as not found.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.audio_decode import decode_mono_float
from immich_memories.audio.audio_hops import RATE

logger = logging.getLogger(__name__)

# Silence reads as this much, not as minus infinity.
_FLOOR = 1e-7
# The bands listened to, with the drop in dB that counts in each: the tune and chords, then all of
# the song. Chosen where 1 asking in 100 passes on unshaped songs, at lengths of 4 to 16 bars.
_HEARD = (((150.0, 2000.0), 2.5), ((0.0, float(RATE)), 5.0))
_SIDE_BARS = 4
_MIN_BARS = 2
# Flash plays a quiet part early rather than late: how far from the planned start to look.
_EARLY_SECONDS = 10.0
_LATE_SECONDS = 6.0


@dataclass(frozen=True)
class QuietPart:
    """A quiet part in seconds of the song, and how far in dB most of it sits under its sides."""

    start: float
    end: float
    depth: float


def _levels(mono: np.ndarray, edges: np.ndarray, band: tuple[float, float]) -> np.ndarray:
    spectrum = np.fft.rfft(mono)
    hertz = np.fft.rfftfreq(mono.size, 1 / RATE)
    spectrum[(hertz < band[0]) | (hertz >= band[1])] = 0
    heard = np.fft.irfft(spectrum, mono.size)
    cuts = (edges * RATE).astype(int)
    return np.array([10 * np.log10(np.mean(heard[a:b] ** 2) + _FLOOR) for a, b in pairwise(cuts)])


def _window(
    levels: np.ndarray, starts: list[int], bars: int, enough: float
) -> tuple[float, int, float] | None:
    """(drop, first bar, level of its quieter side) of the window of ``bars`` that is down.

    The drop is what three bars in four of it sit under that side by, or more. Of the windows that
    drop ``enough``, the one lowest on the whole wins: a loud bar at one end costs it.
    """
    found: tuple[float, tuple[float, int, float]] | None = None
    for first in starts:
        inside = levels[first : first + bars]
        before = np.median(levels[max(first - _SIDE_BARS, 0) : first])
        side = float(min(before, np.median(levels[first + bars : first + bars + _SIDE_BARS])))
        drop = side - float(np.percentile(inside, 75))
        lower = side - float(inside.mean())
        if drop >= enough and (found is None or lower > found[0]):
            found = lower, (drop, first, side)
    return found[1] if found else None


def find_quiet_part(
    mono: np.ndarray, edges: np.ndarray, planned_start: float, planned_bars: int
) -> QuietPart | None:
    """Where the quiet part of ``planned_bars`` landed, or None.

    ``edges`` are the song's bar lines in seconds.
    """
    edges = edges[edges <= mono.size / RATE]
    # Two bars stay on each side: the song's opening and ending are quiet by nature.
    starts = [
        first
        for first in range(_MIN_BARS, edges.size - 1 - _MIN_BARS - planned_bars)
        if -_EARLY_SECONDS <= edges[first] - planned_start <= _LATE_SECONDS
    ]
    for band, enough in _HEARD:
        levels = _levels(mono, edges, band)
        if not (window := _window(levels, starts, planned_bars, enough)):
            continue
        drop, first, side = window
        end = first + planned_bars
        # The window has the planned length; a bar at its edge that is not down is not part of it.
        while end - first > _MIN_BARS and levels[first] > side - drop / 2:
            first += 1
        while end - first > _MIN_BARS and levels[end - 1] > side - drop / 2:
            end -= 1
        return QuietPart(float(edges[first]), float(edges[end]), round(drop, 1))
    return None


def _planned(shape: dict[str, Any]) -> tuple[int, int] | None:
    """The planned quiet part as (bars before it, its bars), or None when the song has none."""
    if shape.get("reason"):
        return None
    at = 0
    for role, bars in shape.get("plan") or ():
        if role == "quiet":
            return at, bars
        at += bars
    return None


def _bar_lines(record: dict[str, Any], bar_seconds: float, seconds: float) -> np.ndarray:
    """The song map's bar lines; without them the score's bars, counted from the first sample."""
    if bars := (record.get("map") or {}).get("bars"):
        return np.array([*(bar["downbeat"] for bar in bars), seconds])
    return np.arange(0.0, seconds + bar_seconds, bar_seconds)


def record_quiet_part(audio: Path, score_path: Path, record_path: Path) -> None:
    """Add where the quiet part was planned and found to the take's shape and song map records.

    A song given no quiet part is left alone. Never raises.
    """
    try:
        shape_path = score_path.with_suffix(".shape.json")
        if not shape_path.is_file():
            return
        shape = json.loads(shape_path.read_text(encoding="utf-8"))
        if (score := parse_score(score_path.read_text(encoding="utf-8"))) is None:
            return
        count, unit = score.metres[0]
        bar_seconds = count * 4 / unit * 60 / score.bpm
        planned = _planned(shape)
        if not planned or (mono := decode_mono_float(audio, RATE)) is None:
            return
        record = json.loads(record_path.read_text(encoding="utf-8"))
        edges = _bar_lines(record, bar_seconds, mono.size / RATE)
        before, bars = planned
        start = before * bar_seconds
        found = find_quiet_part(mono, edges, start, bars)
        quiet = {
            "planned": [round(start, 2), round((before + bars) * bar_seconds, 2)],
            "found": {k: round(v, 2) for k, v in asdict(found).items()} if found else None,
        }
        for path, content in ((shape_path, shape), (record_path, record)):
            path.write_text(json.dumps(content | {"quiet_part": quiet}, indent=1), encoding="utf-8")
        logger.info(
            "Quiet part planned at %.0f s, %s",
            start,
            f"found at {found.start:.0f} s" if found else "not found",
        )
    except Exception as error:
        # WHY broad: a by-product; no way of failing to make it may cost the music.
        logger.warning("No record of the quiet part (%s)", type(error).__name__)
