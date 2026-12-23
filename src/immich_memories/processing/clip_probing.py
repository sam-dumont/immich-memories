"""Video probing and metadata extraction utilities."""

from __future__ import annotations

import contextlib
import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.processing.probe_cache import ProbeCache, VideoProbe

logger = logging.getLogger(__name__)


def _source_probe(video_path: Path, probe_cache: ProbeCache | None) -> VideoProbe:
    from immich_memories.processing.probe_cache import ProbeCache

    return (probe_cache or ProbeCache()).get(video_path)


def probe_format_duration(path: Path) -> float:
    """The container's duration in seconds, or 0.0 when ffprobe will not say.

    A bare ffprobe call with no path validation and no cache, for files the app wrote
    itself (a mixed track, a rendered film) or that a caller has already checked.
    """
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, path is not shell-interpreted
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return float(result.stdout.strip())
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        logger.debug("Could not read duration of %s (%s)", path.name, type(exc).__name__)
        return 0.0


def get_video_duration(video_path: Path, *, probe_cache: ProbeCache | None = None) -> float:
    """Return format duration, optionally reusing a caller-owned run cache."""
    from immich_memories.processing.probe_cache import ProbeError

    try:
        return _source_probe(video_path, probe_cache).duration_seconds
    except ProbeError as exc:
        logger.error("FFprobe error: %s", exc)
        return 0.0


def get_video_codec(video_path: Path, *, probe_cache: ProbeCache | None = None) -> str:
    """Return the main video stream's codec name, or "" when the source cannot be inspected."""
    from immich_memories.processing.probe_cache import ProbeError

    try:
        return _source_probe(video_path, probe_cache).codec.lower()
    except ProbeError as exc:
        logger.debug("FFprobe could not name the codec: %s", exc)
        return ""


def has_container_crop(video_path: Path, *, probe_cache: ProbeCache | None = None) -> bool:
    """Whether the file shows only part of its coded frame, as iPhone clips do."""
    from immich_memories.processing.probe_cache import ProbeError

    try:
        return _source_probe(video_path, probe_cache).container_crop
    except (ProbeError, OSError, ValueError) as exc:
        logger.debug("FFprobe could not read the container crop: %s", exc)
        return False


def get_main_video_stream_map(video_path: Path, *, probe_cache: ProbeCache | None = None) -> str:
    """Find the main (highest-resolution) video stream in a file.

    iPhone Live Photo videos can embed a depth map as stream 0
    (512x512, 1fps, hevc). This function probes all video streams
    and returns the ffmpeg -map argument for the largest one.

    Returns:
        ffmpeg map string like "0:v:0" or "0:1" for use with -map.
    """
    with contextlib.suppress(Exception):
        probe = _source_probe(video_path, probe_cache)
        if probe.video_stream_index:
            logger.debug(
                "Selected video stream %d (%dx%d)",
                probe.video_stream_index,
                probe.width,
                probe.height,
            )
            return f"0:{probe.video_stream_index}"
    return "0:v:0"
