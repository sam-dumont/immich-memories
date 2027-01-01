"""How far the music steps back in the film's quiet parts.

The score plays the same song there at half its pace (`score_shape`), and Flash plays that anywhere
from as loud as the verse to a few dB under it. This lowers the rest of the way, so every film's
music steps back by about the same. Each drop ends where the next section starts in the finished
song. Before the film's biggest moment that section has to be a chorus.
"""

from __future__ import annotations

import json
import logging
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.song_loop import RATE, decode_stereo, write_wav
from immich_memories.audio.song_map import note_quiet, section_start, song_peak

logger = logging.getLogger(__name__)

# How far under the bars before it the quiet part sits, Flash's own playing included. The songs
# kept by ear were 0.6 to 4 dB down; from 10 dB it sounds like another track.
QUIET_DB = 3.5
# Less than this is not heard.
_LEAST_DB = 0.5


def _level(audio: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(np.square(audio, dtype=np.float64)) + 1e-12))


def step_back(audio: np.ndarray, start: float, peak: float, bar: float) -> tuple[np.ndarray, float]:
    """``audio`` lowered from ``start`` to ``peak`` (seconds), and by how many dB."""
    first, last = round(start * RATE), min(round(peak * RATE), audio.shape[0])
    ramp = min(round(bar * RATE), (last - first) // 2)
    before = audio[max(first - (last - first), 0) : first]
    if first <= 0 or ramp <= 0 or not before.any():
        return audio, 0.0
    already = _level(before) - _level(audio[first:last])
    drop = min(QUIET_DB - already, QUIET_DB)
    if drop < _LEAST_DB:
        return audio, 0.0
    slope = (1 - np.cos(np.linspace(0, np.pi, ramp))) / 2
    depth = np.concatenate([slope, np.ones(last - first - 2 * ramp), slope[::-1]])
    lowered = audio.copy()
    lowered[first:last] *= (10 ** (-drop * depth / 20))[:, None].astype(audio.dtype)
    return lowered, drop


def _planned(shape: dict[str, Any]) -> list[tuple[int, int, str]]:
    """Each quiet part as (bars before it, its bars, what follows it)."""
    if shape.get("reason"):
        return []
    parts = []
    at = 0
    for (role, bars), (following, _) in pairwise(shape.get("plan") or ()):
        if role == "quiet":
            parts.append((at, bars, following))
        at += bars
    return parts


def _anchored(
    audio: Path, planned: list[tuple[int, int, str]], bar: float
) -> list[tuple[float, float]]:
    stretches = []
    for before, bars, following in planned:
        anchor = song_peak if following == "peak" else section_start
        end = anchor(audio, (before + bars) * bar)
        if end is not None:
            stretches.append((end - bars * bar, end))
    return stretches


def _lower(audio: Path, stretches: list[tuple[float, float]], bar: float) -> list[dict[str, float]]:
    original = decode_stereo(audio)
    output = original.copy()
    notes = []
    for start, end in stretches:
        # A previous drop may sit in the bars we measure this one against.
        lowered, drop = step_back(original, start, end, bar)
        first, last = round(start * RATE), round(end * RATE)
        output[first:last] = lowered[first:last]
        notes.append({"start": round(start, 2), "end": round(end, 2), "lowered_db": round(drop, 1)})
        logger.info("Quiet part from %.1f to %.1f s, lowered by %.1f dB", start, end, drop)
    if any(note["lowered_db"] for note in notes):
        write_wav(output, audio)
    return notes


def play_quiet_part(audio: Path, score_path: Path) -> None:
    """Lower each quiet part heard in ``audio`` and record it in the take's shape and song map.

    A song given no quiet part is left alone. Never raises.
    """
    try:
        shape_path = score_path.with_suffix(".shape.json")
        if not shape_path.is_file():
            return
        shape = json.loads(shape_path.read_text(encoding="utf-8"))
        planned = _planned(shape)
        score = parse_score(score_path.read_text(encoding="utf-8"))
        if not planned or score is None:
            return
        count, unit = score.metres[0]
        bar = count * 4 / unit * 60 / score.bpm
        stretches = _anchored(audio, planned, bar)
        if not stretches:
            return
        shape["quiet_parts"] = _lower(audio, stretches, bar)
        shape.pop("quiet_part", None)
        shape_path.write_text(json.dumps(shape, indent=1), encoding="utf-8")
        note_quiet(audio, stretches)
    except Exception as error:
        # WHY broad: a nicety; no way of failing to make it may cost the music.
        logger.warning("The quiet part plays as it is (%s)", type(error).__name__)
