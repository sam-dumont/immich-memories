"""A route map as a clip of the film: the frames, drawn side by side, piped into FFmpeg."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

import cv2
import numpy as np

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.memory_budget import available_cpus, memory_budget
from immich_memories.processing.picture_mix import RGB_WHITE, OrdinaryRgb
from immich_memories.route_map.painter import Painter
from immich_memories.titles.encoding import title_color_filter, title_encoder_args

__all__ = ["frames_at_once", "render_route"]

logger = logging.getLogger(__name__)

_MOST_WORKERS = 4
# What drawing one frame holds at its peak, by its pixels. All of them together get a quarter of
# the memory, for the rest of the film's making needs the others, and never more than this.
_BYTES_A_PIXEL, _BYTES_BESIDE_A_CHIP = 45, 16
_SHARE_OF_MEMORY = 4
_MOST_BYTES = 300_000_000


def render_route(painter: Painter, output: Path, plan: EncodingPlan, *, held: bool = False) -> Path:
    """Draw the map into a silent clip that the assembler takes like any other; `held`, one frame
    of it, with its words, for as long."""
    width, height = painter.size
    fps = painter.ride.fps
    seconds = len(painter) / fps
    if painter.hdr_prints:
        fmt = "rgb48le"
        vf = (
            f"scale=in_range=full:out_color_matrix=bt2020:out_range=tv,format={plan.pixel_format}"
            + get_colorspace_filter(plan.target_transfer.value)
        )
        draw = _with_highlights(painter, plan)
    else:
        fmt, vf = "rgb24", title_color_filter(plan)
        draw = painter.frame
    command = [
        "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", fmt, "-s", f"{width}x{height}",
        "-r", str(fps), "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", vf, *title_encoder_args(plan),
        "-c:a", "aac", "-b:a", "128k", "-t", str(seconds), "-movflags", "+faststart",
        str(output),
    ]  # fmt: skip
    command = with_cpu_threads(apply_hardware_encode(command, pixel_format=plan.pixel_format))
    try:
        code, tail = write_frames_to_ffmpeg(
            command, _held(painter, draw) if held else _frames(painter, draw)
        )
    finally:
        if painter.chip is not None:
            painter.chip.close()
    if code:
        raise RuntimeError(f"Route map FFmpeg failed: {tail[-500:]}")
    logger.info("Route map: %d frames", len(painter))
    return output


def frames_at_once(pixels: int, memory: int | None, cpus: int, *, on_chip: bool = False) -> int:
    """How many frames are drawn side by side: one in a small container or of a very large film,
    four at most. A frame whose ground is drawn on the graphics chip holds less here."""
    if memory is None:
        return 1
    fit = min(memory // _SHARE_OF_MEMORY, _MOST_BYTES) // (
        pixels * (_BYTES_BESIDE_A_CHIP if on_chip else _BYTES_A_PIXEL)
    )
    return max(1, min(_MOST_WORKERS, cpus, fit))


def _with_highlights(painter: Painter, plan: EncodingPlan) -> Callable[[int], np.ndarray]:
    """Put the paper and each print in the same light before returning to the film's transfer."""
    space = OrdinaryRgb(plan.target_transfer.value)
    paper = np.rint(np.linspace(0, RGB_WHITE, 256)).astype(np.int16)

    def draw(number: int) -> np.ndarray:
        frame = np.asarray(cv2.LUT(painter.frame(number), paper), np.int16)
        for shown in painter.hdr_prints:
            shown.draw(frame, number / painter.ride.fps)
        return space.back(frame)

    return draw


def _held(painter: Painter, draw: Callable[[int], np.ndarray]) -> Iterator[bytes]:
    last = min(int(painter.ride.arrives * painter.ride.fps), len(painter) - 1)
    return repeat(draw(last).tobytes(), len(painter))


def _frames(painter: Painter, draw: Callable[[int], np.ndarray]) -> Iterator[bytes]:
    """Every frame in order, a few drawn at once and no more held than that."""
    memory = memory_budget()
    width, height = painter.size
    on_chip = painter.chip is not None and painter.chip.draws
    workers = frames_at_once(
        width * height, memory.size if memory else None, available_cpus(), on_chip=on_chip
    )
    with ThreadPoolExecutor(workers, thread_name_prefix="route-map") as pool:
        coming: deque[Future[bytes]] = deque()
        for index in range(len(painter)):
            # While the map stands still, one picture is all of its frames.
            if index not in painter.still[1:]:
                last = pool.submit(lambda number: draw(number).tobytes(), index)
            coming.append(last)
            if len(coming) > workers:
                yield coming.popleft().result()
        while coming:
            yield coming.popleft().result()
