"""A stretch of film that FFmpeg reads and writes, and Python draws on in between, frame by frame."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path

import numpy as np

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import (
    read_frames_from_ffmpeg,
    write_frames_to_ffmpeg,
)
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter

from .encoding import title_encoder_args

__all__ = ["encode_frames", "film_layout", "redrawn", "tagged"]


def film_layout(plan: EncodingPlan) -> str:
    """The flat 4:2:0 a film of this plan is drawn in."""
    return "yuv420p10le" if plan.hdr else "yuv420p"


def tagged(plan: EncodingPlan) -> str:
    """The filters that say what the frames are in: the film's layout, colours and range."""
    transfer = plan.target_transfer.value if plan.hdr else "sdr"
    return f"format={film_layout(plan)}{get_colorspace_filter(transfer)}:range=tv"


def encode_frames(cmd: list[str], frames: Iterable[bytes], what: str = "ending") -> None:
    returncode, said = write_frames_to_ffmpeg(cmd, frames)
    if returncode != 0:
        raise EncodeFailed(f"The {what} could not be encoded: {said[-2000:]}")


def redrawn(
    reads: list[str],
    draw: Callable[[np.ndarray, int], np.ndarray],
    output_path: Path,
    size: tuple[int, int],
    length: tuple[int, float, float],
    plan: EncodingPlan,
    what: str = "ending",
) -> None:
    """What `reads`, an FFmpeg command without its output, shows, each frame as `draw` makes it of
    the flat frame and its number. `length` is how many frames, how many seconds and the rate."""
    (width, height), (frames, duration, fps) = size, length
    layout = film_layout(plan)
    writes = [
        "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", layout, "-s", f"{width}x{height}",
        "-r", str(fps), "-i", "pipe:0",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration}",
        "-filter_complex", f"[0:v]{tagged(plan)},format={plan.pixel_format}[video]",
        "-map", "[video]", "-map", "1:a",
        *title_encoder_args(plan), "-c:a", "aac", "-b:a", "128k",
        "-frames:v", str(frames), "-t", str(duration), "-r", str(fps),
        "-movflags", "+faststart", str(output_path),
    ]  # fmt: skip
    writes = apply_hardware_encode(writes, pixel_format=plan.pixel_format, video_label="video")
    pixel = np.dtype("<u2" if plan.hdr else "u1")
    read = read_frames_from_ffmpeg(
        with_cpu_threads([*reads, "-f", "rawvideo", "-pix_fmt", layout, "pipe:1"]),
        width * height * 3 // 2 * pixel.itemsize,
    )
    # Closed here, not when it is collected: a failed encode must end the reader too.
    with closing(read):
        drawn = (draw(np.frombuffer(frame, pixel), at).tobytes() for at, frame in enumerate(read))
        encode_frames(with_cpu_threads(writes), drawn, what)
