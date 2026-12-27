"""Where the music waits between two sounds of the film instead of pumping up and down.

The compressor that lowers the music brings it back within about 0.6 s, fast enough for one photo
between two clips. In a pause between two words it would rise and drop again without ever being
heard at its own level, so there it stays low.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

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

Gap = tuple[float, float]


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


def gap_filter(gaps: Sequence[Gap]) -> str:
    """FFmpeg filter that puts quiet sound into ``gaps`` for the compressor to hear."""
    if not gaps:
        return "anull"
    inside = "+".join(f"between(t,{start:.3f},{end:.3f})" for start, end in gaps)
    # Filters switched on by the clock look at it once per audio frame. `aeval` looks at it for
    # every sample, which took a minute for ten minutes of film with a clip every ten seconds.
    return f"volume=0:enable='{inside}',dcshift={_GAP_LEVEL}:enable='{inside}'"
