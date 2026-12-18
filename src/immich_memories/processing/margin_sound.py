"""A video's sound a little beyond its window, for a J or L cut to read (#2474).

A prepared video segment holds exactly the selected window, so the sound a split
lets lead or trail the picture has to be read from the source while it is on disk:
`extract_margin_sound` keeps it, losslessly, in a file beside the segment.

A segment cut by stream copy starts on the keyframe before the window, not on the
window itself, so where the picture's sound sits in that file is measured rather than
assumed, and the file reaches back far enough to hold it: `locate_picture_sound` finds the loudest second the picture plays inside it.
Sound that cannot be found (silence, a source without audio) is no split, never a
guess, and the clip keeps its sound with its picture.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import numpy as np

from immich_memories.processing.split_edits import MARGIN_SECONDS

logger = logging.getLogger(__name__)

MARGIN_SUFFIX = ".sound.m4a"
# A stream-copied segment opens on the keyframe before its window, up to a GOP early:
# the margin reaches back this much further so the picture's sound is still inside it.
_KEYFRAME_REACH = 3.0
# Sound is matched at this rate: a sample is an eighth of a millisecond.
_MATCH_RATE = 8_000
# The stretch of the picture's sound matched against the file.
_PROBE_SECONDS = 1.0
# Quieter than this, a stretch says nothing about where it is.
_QUIET_RMS = 1e-3
# The same sound decoded twice matches near 1; anything lower is another sound.
_SAME_SOUND = 0.9
# The best match must beat any other more than this far from it by this much.
_DISTINCT_SECONDS = 0.005
_DISTINCT_MARGIN = 0.1
# Two decodes of one sound may end a few milliseconds apart.
_SLACK = 0.02
# A cut copied from a video's first frame opens on its encoder's priming (an AAC
# encoder's is 44 ms), which a decode of the source skips: the picture's sound then
# starts that much before the margin sound does.
_PRIMING = 0.1
_TIMEOUT_S = 120


def margin_sound_path(segment: Path) -> Path:
    """Where a segment's margin sound lives: beside it, under the same name."""
    return segment.with_name(f"{segment.stem}{MARGIN_SUFFIX}")


def margin_start(start: float) -> float:
    """Where in the source a window's margin sound begins: its clock's zero."""
    return max(0.0, start - MARGIN_SECONDS - _KEYFRAME_REACH)


def extract_margin_sound(source: Path, start: float, end: float, segment: Path) -> Path | None:
    """Keep the source's sound from a little before `start` to a little after `end`.

    Returns the file, or None when the source has no sound to keep.
    """
    target = margin_sound_path(segment)
    begin = margin_start(start)
    command = [
        "ffmpeg", "-v", "error", "-y",
        "-ss", f"{begin:.6f}", "-i", str(source),
        "-t", f"{end + MARGIN_SECONDS - begin:.6f}",
        "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000", "-c:a", "alac",
        str(target),
    ]  # fmt: skip
    try:
        result = subprocess.run(  # noqa: S603
            command, capture_output=True, text=True, timeout=_TIMEOUT_S
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("No margin sound for %s: %s", segment.name, error)
        target.unlink(missing_ok=True)
        return None
    if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        # A source without sound has none to lead or trail; that is no failure.
        target.unlink(missing_ok=True)
        return None
    return target


def _decode(source: list[str]) -> np.ndarray | None:
    """A sound as mono samples at the match rate, from FFmpeg input arguments."""
    command = [
        "ffmpeg", "-v", "error", *source, "-map", "0:a:0", "-vn",
        "-ac", "1", "-ar", str(_MATCH_RATE), "-f", "f32le", "-",
    ]  # fmt: skip
    try:
        result = subprocess.run(  # noqa: S603
            command, capture_output=True, check=True, timeout=_TIMEOUT_S
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return np.frombuffer(result.stdout, dtype=np.float32)


def _loudest_stretch(sound: np.ndarray, width: int) -> int | None:
    """Where the loudest `width` samples of a sound start, or None when it is all quiet."""
    if len(sound) < width:
        return None
    energy = np.concatenate(([0.0], np.cumsum(sound.astype(np.float64) ** 2)))
    windows = energy[width:] - energy[:-width]
    start = int(np.argmax(windows))
    return start if np.sqrt(windows[start] / width) >= _QUIET_RMS else None


def _best_match(haystack: np.ndarray, needle: np.ndarray) -> tuple[int, float]:
    """Where `needle` sits in `haystack`, and how alike they are there (1 is identical)."""
    size = len(haystack) + len(needle)
    spectrum = np.fft.rfft(haystack, size) * np.conj(np.fft.rfft(needle, size))
    products = np.fft.irfft(spectrum, size)[: len(haystack) - len(needle) + 1]
    energy = np.concatenate(([0.0], np.cumsum(haystack.astype(np.float64) ** 2)))
    local = np.sqrt(np.maximum(energy[len(needle) :] - energy[: -len(needle)], 1e-12))
    score = products / (local * np.linalg.norm(needle))
    position = int(np.argmax(score))
    # A sound that repeats (a hum, a held note) matches as well a cycle away: such a
    # match says nothing about where the picture is, so it counts as no match.
    elsewhere = np.abs(np.arange(len(score)) - position) > _MATCH_RATE * _DISTINCT_SECONDS
    runner_up = float(score[elsewhere].max()) if elsewhere.any() else 0.0
    best = float(score[position])
    return position, best if best - runner_up >= _DISTINCT_MARGIN else 0.0


def locate_picture_sound(
    margins: Path, played: list[str], length: float
) -> tuple[float, float] | None:
    """Seconds of margin sound before and after the picture's own sound, or None.

    `played` is the FFmpeg input carrying the sound exactly as the picture plays it.
    `before` is negative, by at most `_PRIMING`, where the picture's sound opens on
    encoder priming the margin sound doesn't hold.
    """
    width = int(_PROBE_SECONDS * _MATCH_RATE)
    heard = _decode(played)
    kept = _decode(["-i", str(margins)])
    if heard is None or kept is None or len(kept) < width:
        return None
    heard = heard[: int(length * _MATCH_RATE)]
    offset = _loudest_stretch(heard, width)
    if offset is None:
        return None
    position, likeness = _best_match(kept, heard[offset : offset + width])
    before = (position - offset) / _MATCH_RATE
    after = len(kept) / _MATCH_RATE - before - length
    logger.debug(
        "Margin match %.3f: %.2f s kept, %.2f s before, %.2f s after",
        likeness,
        len(kept) / _MATCH_RATE,
        before,
        after,
    )
    if likeness < _SAME_SOUND:
        return None
    if before < -_PRIMING or after < -_SLACK:
        # The picture's sound runs past what was kept: this is not its source.
        return None
    return before, max(after, 0.0)
