"""A route map as a clip of the film: the frames, drawn side by side, piped into FFmpeg."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.memory_budget import available_cpus, memory_budget
from immich_memories.route_map.painter import Painter
from immich_memories.titles.encoding import title_color_filter, title_encoder_args

__all__ = ["frames_at_once", "render_route"]

logger = logging.getLogger(__name__)

_MOST_WORKERS = 4
# What drawing one frame holds at its peak, by its pixels. All of them together get a quarter of
# the memory, for the rest of the film's making needs the others, and never more than this.
_BYTES_A_PIXEL = 45
_SHARE_OF_MEMORY = 4
_MOST_BYTES = 300_000_000


def render_route(painter: Painter, output: Path, plan: EncodingPlan, *, held: bool = False) -> Path:
    """Draw the map into a silent clip that the assembler takes like any other; `held`, one frame
    of it, with its words, for as long."""
    width, height = painter.size
    fps = painter.ride.fps
    seconds = len(painter) / fps
    command = [
        "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
        "-r", str(fps), "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", title_color_filter(plan), *title_encoder_args(plan),
        "-c:a", "aac", "-b:a", "128k", "-t", str(seconds), "-movflags", "+faststart",
        str(output),
    ]  # fmt: skip
    command = with_cpu_threads(apply_hardware_encode(command, pixel_format=plan.pixel_format))
    code, tail = write_frames_to_ffmpeg(command, _held(painter) if held else _frames(painter))
    if code:
        raise RuntimeError(f"Route map FFmpeg failed: {tail[-500:]}")
    logger.info("Route map: %d frames", len(painter))
    return output


def frames_at_once(pixels: int, memory: int | None, cpus: int) -> int:
    """How many frames are drawn side by side: one in a small container or of a very large film,
    four at most."""
    if memory is None:
        return 1
    fit = min(memory // _SHARE_OF_MEMORY, _MOST_BYTES) // (pixels * _BYTES_A_PIXEL)
    return max(1, min(_MOST_WORKERS, cpus, fit))


def _held(painter: Painter) -> Iterator[bytes]:
    last = min(int(painter.ride.arrives * painter.ride.fps), len(painter) - 1)
    return repeat(painter.frame(last).tobytes(), len(painter))


def _frames(painter: Painter) -> Iterator[bytes]:
    """Every frame in order, a few drawn at once and no more held than that."""
    memory = memory_budget()
    width, height = painter.size
    workers = frames_at_once(width * height, memory.size if memory else None, available_cpus())
    with ThreadPoolExecutor(workers, thread_name_prefix="route-map") as pool:
        coming: deque[Future[bytes]] = deque()
        for index in range(len(painter)):
            # While the map stands still, one picture is all of its frames.
            if index not in painter.still[1:]:
                last = pool.submit(lambda number: painter.frame(number).tobytes(), index)
            coming.append(last)
            if len(coming) > workers:
                yield coming.popleft().result()
        while coming:
            yield coming.popleft().result()
