"""Where the film's own sound is heard, and so where the music waits and where it plays.

The compressor that lowers the music brings it back within about 0.6 s, fast enough for one photo
between two clips. In a pause between two words it would rise and drop again without ever being
heard at its own level, so there it stays low.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

import numpy as np

from immich_memories.audio.audio_decode import audio_timeout

logger = logging.getLogger(__name__)

# Music needs about 0.6 s to come back: in a gap shorter than twice that it would leave again
# as soon as it had arrived.
SHORT_GAP_SECONDS = 1.3
# How far ahead of the film the compressor listens: the music is down when a sound starts, and
# already on its way back when it ends.
HEARS_AHEAD_SECONDS = 0.3
# What the compressor hears in a short gap: quiet sound, which keeps the music about 9 dB below
# its own level. Speech takes it down about 15 dB.
_GAP_LEVEL = 0.1

# Below this (-50 dB) a clip's own music is gone. The level the compressor reacts to (-34 dB)
# would call a soft choir silent and play the song over it.
_INAUDIBLE = 0.003
_RATE = 8000
_BLOCK = 0.02  # seconds

Gap = tuple[float, float]


def loud_moments(loudness: Sequence[tuple[float, float]], speech: Sequence[Gap]) -> list[Gap]:
    """Short runs of loud half-seconds outside speech, on the video's own clock."""
    from immich_memories.analysis.clips.clip_facts import LOUDNESS_BIN_SECONDS

    if not loudness:
        return []
    threshold = median(db for _, db in loudness) + 8
    runs: list[Gap] = []
    for at, db in loudness:
        # The bank places each bin to the millisecond, including a minute heard mid-clip.
        end = round(at + LOUDNESS_BIN_SECONDS, 3)
        if db < threshold or any(start < end and stop > at for start, stop in speech):
            continue
        if runs and at == runs[-1][1]:
            runs[-1] = (runs[-1][0], end)
        else:
            runs.append((at, end))
    return [(start, end) for start, end in runs if round(end - start, 3) <= 6]


def short_gaps(
    video_path: Path, source_filter: str, threshold: float, duration: float
) -> list[Gap]:
    """The silences between two sounds of the film that are too short for the music to return.

    ``source_filter`` is what the mix does to that sound and ``threshold`` the level its compressor
    reacts to, so silence here is silence there. If FFmpeg can't tell, there are no gaps, and the
    music comes back after each sound.
    """
    command = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(video_path),
        "-filter_complex",
        f"[0:a]{source_filter}silencedetect=noise={threshold}:duration=0.2[heard]",
        "-map",
        "[heard]",
        "-f",
        "null",
        "-",
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, check=True, timeout=audio_timeout(duration)
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning(
            "Could not find where the clips' sound plays (%s); the music comes back after each one",
            type(error).__name__,
        )
        return []
    starts = [float(at) for at in re.findall(r"silence_start: (-?[\d.]+)", done.stderr)]
    ends = [float(at) for at in re.findall(r"silence_end: (-?[\d.]+)", done.stderr)]
    return [
        (start, end)
        for start, end in zip(starts, ends, strict=False)
        # The film's first and last silence have sound on one side only.
        if start > 0.1 and end < duration - 0.1 and end - start < SHORT_GAP_SECONDS
    ]


@dataclass(frozen=True)
class Heard:
    """A stretch of a clip's own music, which is all there from ``full`` to ``fades``.

    It comes in from ``comes`` on and is gone at ``gone``. On a cut both happen at once.
    """

    comes: float
    full: float
    fades: float
    gone: float


def while_heard(
    windows: Sequence[Gap], video_path: Path, source_filter: str, duration: float
) -> list[Heard]:
    """Where the film's own music can be heard in ``windows``, the clips that have some.

    A silence long enough for the song to come back ends its absence, whatever made the clip
    fall silent. If FFmpeg can't tell, a clip is heard from its first frame to its last.
    """
    heard = [Heard(start, start, end, end) for start, end in windows]
    if not heard:
        return []
    levels = _levels(video_path, source_filter, duration)
    for silent_from, silent_to in _long_silences(levels):
        fades, gone = _fade_before(levels, silent_from)
        # The sound after a silence, played backwards, fades into it.
        late, later = _fade_before(levels[::-1], len(levels) * _BLOCK - silent_to)
        full, comes = (len(levels) * _BLOCK - at for at in (late, later))
        apart = [part for part in heard if part.gone <= silent_from or part.comes >= silent_to]
        for part in (part for part in heard if part not in apart):
            if part.comes < silent_from:
                apart.append(replace(part, fades=max(part.full, fades), gone=gone))
            if part.gone > silent_to:
                apart.append(replace(part, comes=comes, full=min(part.fades, full)))
        heard = sorted(apart, key=lambda part: part.comes)
    return heard


def _levels(video_path: Path, source_filter: str, duration: float) -> np.ndarray:
    """The loudest sample in each block of the film's own sound; none when it can't be read."""
    command = [
        *("ffmpeg", "-v", "error", "-i", str(video_path), "-filter_complex"),
        f"[0:a]{source_filter}aresample={_RATE},aformat=flt:channel_layouts=mono[own]",
        *("-map", "[own]", "-f", "f32le", "-"),
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, check=True, timeout=audio_timeout(duration)
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning(
            "Could not hear the clips' own music (%s); the song stays away for each whole clip",
            type(error).__name__,
        )
        return np.empty(0)
    samples = np.abs(np.frombuffer(done.stdout, dtype=np.float32))
    size = int(_RATE * _BLOCK)
    return samples[: len(samples) // size * size].reshape(-1, size).max(axis=1)


def _long_silences(levels: np.ndarray) -> list[Gap]:
    """The silences in which the song has time to come back and leave again."""
    silent = np.concatenate(([False], levels < _INAUDIBLE, [False]))
    edges = [float(edge) * _BLOCK for edge in np.flatnonzero(np.diff(silent))]
    pairs = zip(edges[::2], edges[1::2], strict=True)
    return [(start, end) for start, end in pairs if end - start >= SHORT_GAP_SECONDS]


def _fade_before(levels: np.ndarray, silent_from: float) -> Gap:
    """When the sound before a silence starts to fade, and when that fade is over.

    Read off the moments it is down to half and to a tenth of its level, the middle one of its
    last two seconds. On a cut all of them come with the silence itself.
    """
    end = round(silent_from / _BLOCK)
    last = levels[max(0, end - round(2 / _BLOCK)) : end][::-1]
    if not len(last):
        return silent_from, silent_from
    half, tenth = (int(np.argmax(last >= np.median(last) * share)) for share in (0.5, 0.1))
    # From half to a tenth is 0.4 of an even fade, 0.5 of it came before and 0.1 comes after.
    tenths = (half - tenth) * _BLOCK / 4
    fades, gone = half * _BLOCK + 5 * tenths, tenth * _BLOCK - tenths
    return silent_from - fades, min(silent_from, silent_from - gone)


def gap_filter(gaps: Sequence[Gap]) -> str:
    """FFmpeg filter that puts quiet sound into ``gaps`` for the compressor to hear."""
    if not gaps:
        return "anull"
    inside = "+".join(f"between(t,{start:.3f},{end:.3f})" for start, end in gaps)
    # Filters switched on by the clock look at it once per audio frame. `aeval` looks at it for
    # every sample, which took a minute for ten minutes of film with a clip every ten seconds.
    return f"volume=0:enable='{inside}',dcshift={_GAP_LEVEL}:enable='{inside}'"
