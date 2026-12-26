"""A scene as a clip of the film: the frames, drawn side by side, piped into FFmpeg."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.memory_budget import available_cpus, memory_budget
from immich_memories.route_map.ground import Ground, Paper, Satellite
from immich_memories.route_map.painter import Painter
from immich_memories.route_map.scene import Look, Scene
from immich_memories.titles.encoding import title_color_filter, title_encoder_args
from immich_memories.titles.map_tiles import tile_cache

logger = logging.getLogger(__name__)

_FULL_HD = 1920 * 1080
_MOST_WORKERS = 4
# What drawing one frame holds at its peak, measured at 1080p and 4K; all of them together get
# a quarter of the memory, the rest of the film's making needs the others.
_BYTES_A_PIXEL = 90
_SHARE_OF_MEMORY = 4
# Views looked at before the first frame, to know that the satellite pictures are there.
_TRIED = 5


def paint(
    scene: Scene, width: int, height: int, fps: float, *, hdr: bool = False, tiles: bool = True
) -> Painter:
    """What draws the scene. Without satellite pictures, or when the owner didn't allow asking
    for them (`tiles`), the route is drawn on paper."""
    if not tiles:
        scene = scene.on_paper()
    if scene.look is Look.PAPER or not tiles:
        return Painter(scene, _paper(scene), width, height, fps, hdr=hdr)
    ground: Ground = Satellite(scene.plane)
    painter = Painter(scene, ground, width, height, fps, hdr=hdr)
    last = len(painter) - 1
    views = (painter.journey.camera(round(last * n / (_TRIED - 1))) for n in range(_TRIED))
    if isinstance(ground, Satellite) and not ground.reaches(views, width):
        return Painter(scene.on_paper(), _paper(scene), width, height, fps, hdr=hdr)
    return painter


def only_paper(plan: EncodingPlan, width: int, height: int) -> bool:
    """Whether satellite pictures would take longer than a plain photo of the film does: on
    processors alone, in HDR or above full HD."""
    return plan.encoder == "libx264" and (plan.hdr or width * height > _FULL_HD)


def _paper(scene: Scene) -> Paper:
    return Paper([scene.course, *(other.course for other in scene.others)])


def render_route_map(
    scene: Scene,
    output: Path,
    *,
    width: int,
    height: int,
    fps: float,
    plan: EncodingPlan,
    tiles: bool,
) -> Path:
    """Draw the scene into a silent clip that the assembler takes like any other."""
    tile_cache.release()
    try:
        painter = paint(scene, width, height, fps, hdr=plan.hdr, tiles=tiles)
        seconds = len(painter) / fps
        command = [
            "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
            "-r", str(fps), "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-vf", _colours(plan, fps), *title_encoder_args(plan),
            "-c:a", "aac", "-b:a", "128k", "-t", str(seconds), "-movflags", "+faststart",
            str(output),
        ]  # fmt: skip
        command = with_cpu_threads(apply_hardware_encode(command, pixel_format=plan.pixel_format))
        code, tail = write_frames_to_ffmpeg(command, _frames(painter))
        if code:
            raise RuntimeError(f"Route map FFmpeg failed: {tail[-500:]}")
    finally:
        tile_cache.release()
    logger.info("Route map: %d frames, %d pictures, %s", len(painter), len(scene.stops), scene.look)
    return output


def _colours(plan: EncodingPlan, fps: float) -> str:
    """The film's colours. Most frames repeat the one before: in HDR, where converting one takes
    longer than drawing it, only the others are converted, and then fill the time again."""
    convert = title_color_filter(plan)
    if not plan.hdr:
        return convert
    return f"mpdecimate=hi=0:lo=0,{convert},fps={fps},tpad=stop=-1:stop_mode=clone"


def frames_at_once(pixels: int, memory: int | None, cpus: int) -> int:
    """How many frames are drawn side by side: one in a small container, four at most."""
    if memory is None:
        return 1
    fit = memory // _SHARE_OF_MEMORY // (pixels * _BYTES_A_PIXEL)
    return max(1, min(_MOST_WORKERS, cpus, fit))


def _frames(painter: Painter) -> Iterator[bytes]:
    """Every frame in order, a few drawn at once and no more held than that. One that shows
    the same as the one before it is not drawn again."""
    memory = memory_budget()
    pixels = painter.layout.width * painter.layout.height
    workers = frames_at_once(pixels, memory.size if memory else None, available_cpus())
    with ThreadPoolExecutor(workers, thread_name_prefix="route-map") as pool:
        coming: deque[Future[bytes]] = deque()
        for index in range(len(painter)):
            if painter.repeats(index):
                coming.append(coming[-1])
            else:
                coming.append(pool.submit(lambda number: painter.frame(number).tobytes(), index))
            if len(coming) > workers:
                yield coming.popleft().result()
        while coming:
            yield coming.popleft().result()
