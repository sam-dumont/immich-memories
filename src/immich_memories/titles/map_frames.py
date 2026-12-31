"""Fetch the views of a flight in order and send the finished frames to FFmpeg."""

from __future__ import annotations

import contextlib
import logging
import subprocess
from collections import deque
from collections.abc import Callable, Generator, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import groupby
from pathlib import Path

from PIL import Image

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.memory_budget import (
    available_cpus,
    map_views_at_once,
    memory_budget,
)
from immich_memories.processing.software_fallback import falls_back_to_software
from immich_memories.titles.ffmpeg_pipe import StderrDrain

from .encoding import standalone_title_encoding_plan, title_color_filter, title_encoder_args
from .map_drawing import Beat, FlyConfig, drawn_on
from .map_flight import to_world, view_at
from .map_look import BLUE
from .map_paper import on_paper
from .map_tiles import SATELLITE_URL, CachedStaticMap, TilePrefetcher, tile_cache
from .map_view import seen_from_above, tiles_of_view
from .satellite_views import Camera

logger = logging.getLogger(__name__)

# Frames rendered so far and the card's total, for a caller that reports progress.
FrameProgress = Callable[[int, int], None]
# A 4K frame takes about a second on a CPU: report often enough that a stall guard sees motion.
_FRAME_REPORT_EVERY = 10
# Distinct map views whose tiles are fetched while the current frame renders; the tile
# cache's memory budget caps it further.
LOOKAHEAD_VIEWS = 8


def ground_at(flight: float, cfg: FlyConfig) -> Image.Image:
    """The land at a point of the flight, without anything on it."""
    lat, lon, zoom = view_at(flight, cfg.interps, len(cfg.interps), cfg.width)
    return _on_paper(seen_from_above(lat, lon, zoom, cfg.width, cfg.height), (lat, lon, zoom), cfg)


def _on_paper(
    view: Image.Image, seen_from: tuple[float, float, float], cfg: FlyConfig
) -> Image.Image:
    lat, lon, zoom = seen_from
    known = None
    if cfg.relief is not None:
        from_here = (*to_world(lat, lon), cfg.width / 2.0**zoom)
        known = cfg.relief.seen(from_here, view.size)
        if cfg.below is not None:
            known = known._replace(around=cfg.below.seen(from_here, view.size))
    return on_paper(view, BLUE, known)


def _pictures(views: list[Camera], size: tuple[int, int]) -> Generator[Image.Image]:
    """What each of these views shows, while the tiles of the ones after it are fetched."""
    with TilePrefetcher(CachedStaticMap(1, 1, url_template=SATELLITE_URL)) as prefetch:
        for number, view in enumerate(views, 1):
            for coming in views[number : number + LOOKAHEAD_VIEWS]:
                prefetch.ahead(tiles_of_view(*coming, *size))
            yield seen_from_above(*view, *size)


def _lands(flights: list[float], cfg: FlyConfig) -> Generator[Image.Image]:
    """The land of each of these views, in their order, a few of them printed side by side.

    The pictures are put together here, one view after another, for their store is one thread's.
    Printing them on paper asks nothing but the view, so a view is the same whoever is done first.
    """
    size, budget = (cfg.width, cfg.height), memory_budget()
    at_once = map_views_at_once(size, budget.size if budget else None, cpus=available_cpus())
    views = [view_at(flight, cfg.interps, len(cfg.interps), cfg.width) for flight in flights]
    printed: deque[Future[Image.Image]] = deque()
    with (
        contextlib.closing(_pictures(views, size)) as pictures,
        ThreadPoolExecutor(at_once, thread_name_prefix="map-paper") as printers,
    ):
        for view, picture in zip(views, pictures, strict=True):
            if len(printed) == at_once:
                yield printed.popleft().result()
            printed.append(printers.submit(_on_paper, picture, view, cfg))
        for land in printed:
            yield land.result()


class _CardFrames:
    """A card's frames as raw RGB, each view of the land and each frame made once.

    While the camera stands still the land is the same, and a frame like the one before is the
    same bytes, so a still hold costs one render.
    """

    def __init__(self, cfg: FlyConfig, beats: list[Beat]) -> None:
        self._cfg = cfg
        # One for each time the camera stands somewhere else than in the frame before.
        flights = [flight for flight, _ in groupby(beat.flight for beat in beats)]
        self._lands = _lands(flights, cfg)
        self._land: tuple[float, Image.Image] | None = None
        self._last: tuple[Beat, bytes] | None = None
        self.rendered = 0

    def at(self, beat: Beat) -> bytes:
        """The frame of a beat. They are asked for in the order of the card."""
        if self._land is None or self._land[0] != beat.flight:
            self._land = (beat.flight, next(self._lands))
            self.rendered += 1
        if self._last is None or self._last[0] != beat:
            self._last = (beat, drawn_on(self._land[1], beat, self._cfg).tobytes())
        return self._last[1]

    def close(self) -> None:
        self._lands.close()


@falls_back_to_software
def pipe_frames(
    cfg: FlyConfig,
    output_path: Path,
    beats: list[Beat],
    fps: float,
    encoding_plan: EncodingPlan | None,
    frame_progress: FrameProgress | None = None,
) -> int:
    """Render each frame's map, lay the overlay on it, and pipe raw RGB to FFmpeg.

    Reports every tenth frame to ``frame_progress``. Returns the maps rendered.
    """
    plan = encoding_plan or standalone_title_encoding_plan()
    total = len(beats)
    duration = total / fps
    w, h = cfg.width, cfg.height

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{w}x{h}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(fps),
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
        "-vf",
        title_color_filter(plan),
        *title_encoder_args(plan),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-t",
        str(duration),
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    cmd = with_cpu_threads(apply_hardware_encode(cmd, pixel_format=plan.pixel_format))

    proc = subprocess.Popen(  # noqa: S603
        cmd,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None  # noqa: S101
    stderr_drain = StderrDrain(proc).start()

    frames = _CardFrames(cfg, beats)
    with contextlib.closing(frames), contextlib.suppress(BrokenPipeError):
        for i, beat in enumerate(beats):
            proc.stdin.write(frames.at(beat))
            if i % 30 == 0:
                logger.info("Map fly %d/%d (%d tiles)", i, total, len(tile_cache))
            if frame_progress is not None and (i + 1) % _FRAME_REPORT_EVERY == 0:
                frame_progress(i + 1, total)

    proc.stdin.close()
    proc.wait()
    stderr_tail = stderr_drain.stop()
    if proc.returncode != 0:
        raise EncodeFailed(f"Map fly FFmpeg failed: {stderr_tail[-500:]}")
    if frame_progress is not None:
        frame_progress(total, total)
    return frames.rendered


@falls_back_to_software
def encode_map_frames(
    frames: Callable[[], Iterable[bytes]],
    size: tuple[int, int],
    seconds: float,
    fps: float,
    output_path: Path,
    encoding_plan: EncodingPlan | None,
) -> None:
    """A silent video of frames in eight-bit colours, in the film's own encoding."""
    from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg

    plan = encoding_plan or standalone_title_encoding_plan()
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{size[0]}x{size[1]}", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", title_color_filter(plan), *title_encoder_args(plan),
        "-c:a", "aac", "-b:a", "128k", "-t", str(seconds),
        "-movflags", "+faststart", str(output_path),
    ]  # fmt: skip
    cmd = with_cpu_threads(apply_hardware_encode(cmd, pixel_format=plan.pixel_format))
    code, tail = write_frames_to_ffmpeg(cmd, frames())
    if code:
        raise EncodeFailed(f"Map FFmpeg failed: {tail[-2000:]}")


def create_map_video(
    cfg: FlyConfig,
    output_path: Path,
    beats: list[Beat],
    fps: float,
    encoding_plan: EncodingPlan | None,
    frame_progress: FrameProgress | None = None,
) -> int:
    """Write the flight and release the cached tiles even if the encoder fails."""
    try:
        return pipe_frames(cfg, output_path, beats, fps, encoding_plan, frame_progress)
    finally:
        logger.info("Map tiles: releasing %d cached downloads", len(tile_cache))
        tile_cache.release()
