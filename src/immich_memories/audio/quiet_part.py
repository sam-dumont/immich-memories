"""How far the music steps back in the calm before the film's biggest moment.

The score plays the same song there at half its pace (`score_shape`), and Flash plays that anywhere
from as loud as the verse to a few dB under it. This lowers the rest of the way, so every film's
music steps back by about the same: down over the first bar, and up again over the bar before the
chorus. It goes by the chorus measured in the finished song. Without one there is no drop, because
one in the wrong place is worse than none.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.song_loop import RATE, decode_stereo, write_wav
from immich_memories.audio.song_map import song_peak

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


def play_quiet_part(audio: Path, score_path: Path) -> None:
    """Lower ``audio`` in the calm its song was given, and note it in the take's shape record.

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
        before, bars = planned
        peak = song_peak(audio, (before + bars) * bar)
        if peak is None:
            logger.info("No quiet part before the peak: the song's chorus was not found for sure")
            return
        start = peak - bars * bar
        lowered, drop = step_back(decode_stereo(audio), start, peak, bar)
        if drop:
            write_wav(lowered, audio)
        note = {"start": round(start, 2), "end": round(peak, 2), "lowered_db": round(drop, 1)}
        shape_path.write_text(json.dumps(shape | {"quiet_part": note}, indent=1), encoding="utf-8")
        logger.info("Quiet part from %.1f to %.1f s, lowered by %.1f dB", start, peak, drop)
    except Exception as error:
        # WHY broad: a nicety; no way of failing to make it may cost the music.
        logger.warning("The quiet part plays as it is (%s)", type(error).__name__)
