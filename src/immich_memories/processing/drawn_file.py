"""Whether a file the app has just drawn really plays, for as long as it says."""

from __future__ import annotations

import subprocess
from pathlib import Path

from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.probe_cache import ProbeCache, ProbeError

__all__ = ["check_plays"]

_TIMEOUT_SECONDS = 180
# A file may end a frame or two before its nominal length; the film holds the last one.
_SHORT_BY_SECONDS = 0.15


class CannotDraw(ValueError):
    """A drawing that can't be made or played. Its words go in the log: no file names, no ids."""


def check_plays(path: Path, seconds: float) -> None:
    """Decode the whole picture of a drawn file; `CannotDraw` when it isn't there or falls short.

    Its container can name a length its pictures don't have, so the frames are counted.
    """
    try:
        fps = ProbeCache().get(path).fps
        decoded = subprocess.run(  # noqa: S603
            with_cpu_threads(
                ["ffmpeg", "-nostdin", "-v", "error", "-nostats", "-progress", "pipe:1"]
                + ["-i", str(path), "-map", "0:v:0", "-f", "null", "-"]
            ),
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=True,
        )
    except (ProbeError, OSError, ValueError, subprocess.SubprocessError) as error:
        raise CannotDraw("A drawn file can't be decoded") from error
    counted = [line[6:] for line in decoded.stdout.splitlines() if line.startswith("frame=")]
    frames = int(counted[-1]) if counted else 0
    if fps <= 0 or frames / fps < seconds - _SHORT_BY_SECONDS:
        raise CannotDraw(f"A drawn file has {frames} pictures, too few for {seconds:.1f} s")
