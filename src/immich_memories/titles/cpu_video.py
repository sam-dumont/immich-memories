"""Rasterize text once and animate with FFmpeg on machines without a rendering GPU."""

from __future__ import annotations

import logging
import math
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer
from immich_memories.processing.ffmpeg_runner import run_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.hdr_utilities import WHITE_10BIT, get_colorspace_filter
from immich_memories.processing.software_fallback import falls_back_to_software

from .backgrounds import create_background_for_style
from .cpu_animation import text_animation
from .encoding import (
    frames_in_film_transfer,
    standalone_title_encoding_plan,
    title_color_filter,
    title_encoder_args,
)
from .renderer_pil import RenderSettings, TitleRenderer
from .styles import TitleStyle
from .words_light import words_white

logger = logging.getLogger(__name__)

# WHY 4:2:0 and not RGB: ten-bit RGB is a format FFmpeg's overlay doesn't have.
_FILM_LAYOUT = "yuv420p10le"
_RGB_TO_FILM = "scale=in_range=full:out_color_matrix=bt2020:out_range=tv"


def _still_input(path: Path, duration: float) -> list[str]:
    """A PNG as an FFmpeg input, bounded so the graph finishes without unbounded buffering.

    Its timestamps are whole seconds; round up to cover partial seconds.
    """
    return ["-t", str(math.ceil(duration)), "-loop", "1", "-framerate", "1", "-i", str(path)]


def _film_transfer_input(picture: np.ndarray, scratch: Path, fps: float) -> list[str]:
    """The picture as one raw 16-bit frame, which the graph repeats."""
    path = scratch / "background.rgb"
    np.rint(picture * 65535).astype("<u2").tofile(path)
    height, width = picture.shape[:2]
    return [
        "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{width}x{height}",
        "-framerate", str(fps), "-i", str(path),
    ]  # fmt: skip


def _sdr_graph(
    text: str,
    position: str,
    plan: EncodingPlan,
    fps: float,
    fade_in: float,
    fade_out: tuple[float, float],
    fade_color: str,
) -> str:
    """Everything is drawn and faded in 8-bit SDR; the film's transfer comes last."""
    graph = f"[0:v]fps={fps},format=rgb24[bg];{text}[text];[bg][text]overlay={position}:format=rgb"
    if fade_in:
        graph += f",fade=t=in:st=0:d={fade_in}:color={fade_color}"
    start, seconds = fade_out
    if seconds:
        graph += f",fade=t=out:st={start}:d={seconds}:color={fade_color}"
    return f"{graph},{title_color_filter(plan)}[video]"


def _film_transfer_graph(
    text: str,
    position: str,
    plan: EncodingPlan,
    size: tuple[int, int],
    fps: float,
    duration: float,
    fade_in: float,
    fade_out: tuple[float, float],
    fade_color: str,
) -> str:
    """The picture and the text already hold the film's values: ten bits, nothing converted.

    The fade's colour is a layer of its own, because `fade` only knows 8-bit colours.
    """
    transfer = plan.target_transfer.value
    tags = f"{get_colorspace_filter(transfer)}:range=tv"
    luma = 64 if fade_color == "black" else WHITE_10BIT[transfer]
    graph = (
        f"[0:v]{_RGB_TO_FILM},format={_FILM_LAYOUT}{tags},loop=loop=-1:size=1,"
        f"trim=duration={duration}[bg];"
        f"{text},{_RGB_TO_FILM},format=yuva420p10le{tags}[text];"
        f"[bg][text]overlay={position}:format=yuv420p10"
    )

    def colour(name: str, seconds: float, fade: str) -> str:
        return (
            f"[under{name}];color=c=black:s={size[0]}x{size[1]}:r={fps}:d={seconds},"
            f"format={_FILM_LAYOUT},lutyuv=y={luma}:u=512:v=512,format=yuva420p10le{tags},"
            f"fade={fade}:alpha=1[{name}];"
            f"[under{name}][{name}]overlay=eof_action=pass:format=yuv420p10"
        )

    if fade_in:
        graph += colour("opening", fade_in, f"t=out:st=0:d={fade_in}")
    start, seconds = fade_out
    if seconds:
        graph += colour("closing", duration, f"t=in:st={start}:d={seconds}")
    return f"{graph}{tags},format={plan.pixel_format}[video]"


@falls_back_to_software
def create_title_video(
    title: str,
    subtitle: str | None,
    style: TitleStyle,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    duration: float = 3.5,
    fps: float = 60.0,
    animated_background: bool = False,
    fade_from_white: bool = False,
    background_image: np.ndarray | None = None,
    encoding_plan: EncodingPlan | None = None,
    fade_to_white: bool = False,
    frame_progress: Callable[[int, int], None] | None = None,
    fade_color: str = "white",
    frame_transfer: HdrTransfer = HdrTransfer.NONE,
) -> Path:
    """Render typography once; FFmpeg moves the text over a still background.

    The resolved encoding plan owns codec, transfer, hardware upload, frame rate and
    silent audio. No full-size background or text is rebuilt in Python per frame.
    `frame_transfer` is what `background_image` is in, as in `create_title_video_gpu`.
    """
    started = time.perf_counter()
    plan = encoding_plan or standalone_title_encoding_plan()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    total_frames = int(duration * fps)
    if frame_progress:
        frame_progress(0, total_frames)

    if background_image is None:
        frame_transfer = HdrTransfer.NONE
        background = create_background_for_style(
            width, height, style.background_type, style.background_colors, style.background_angle
        ).convert("RGB")
        background_image = np.asarray(background, dtype=np.float32) / 255.0
    in_film_transfer = frames_in_film_transfer(plan, frame_transfer)
    white = words_white(frame_transfer, background_image if in_film_transfer else None)

    renderer = TitleRenderer(
        style,
        RenderSettings(width, height, fps, duration, False, plan.hdr, white),
        background_image=background_image,
    )
    # Rasterize settled typography once; FFmpeg applies the preset transforms.
    plate = renderer.render_frame(
        title, subtitle, frame_number=int(10 * fps), transparent_background=True
    )
    box = plate.getchannel("A").getbbox() or (0, 0, 1, 1)
    plate = plate.crop(box)
    center_x, center_y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    with tempfile.TemporaryDirectory(prefix="title-plates-", dir=output_path.parent) as scratch:
        plate_path = Path(scratch) / "text.png"
        if in_film_transfer:
            background_input = _film_transfer_input(background_image, Path(scratch), fps)
        else:
            background_path = Path(scratch) / "background.png"
            Image.fromarray((background_image * 255).astype(np.uint8)).save(background_path)
            background_input = _still_input(background_path, duration)
        plate.save(plate_path)
        synthesized = time.perf_counter()
        fade_in = min(0.5, duration / 3)
        fade_out = min(1.0, duration / 3)
        scale, offset_x, offset_y = text_animation(style.animation_preset, duration)
        text = (
            f"[1:v]fps={fps},format=rgba,"
            f"scale=w='max(1,round(iw*{scale}))':h='max(1,round(ih*{scale}))':eval=frame,"
            f"pad={max(2, plate.width * 2)}:{max(2, plate.height * 2)}:(ow-iw)/2:(oh-ih)/2:color=black@0:eval=frame,"
            f"fade=t=in:st=0:d={fade_in}:alpha=1,"
            f"fade=t=out:st={duration - fade_out}:d={fade_out}:alpha=1"
        )
        position = (
            f"x='(W-w)/2+({center_x - width / 2})*{scale}+{offset_x}':"
            f"y='(H-h)/2+({center_y - height / 2})*{scale}+{offset_y}'"
        )
        opens = min(0.8, duration / 3) * fade_from_white
        ends = min(1.5, duration) * fade_to_white
        closes = (duration - ends, ends)
        if in_film_transfer:
            graph = _film_transfer_graph(
                text, position, plan, (width, height), fps, duration, opens, closes, fade_color
            )
        else:
            graph = _sdr_graph(text, position, plan, fps, opens, closes, fade_color)
        cmd = [
            "ffmpeg", "-y", "-filter_complex_threads", "1",
            *background_input, *_still_input(plate_path, duration),
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration}",
            "-filter_complex", graph, "-map", "[video]", "-map", "2:a",
            *title_encoder_args(plan), "-c:a", "aac", "-b:a", "128k",
            "-t", str(duration), "-r", str(fps), "-movflags", "+faststart", str(output_path),
        ]  # fmt: skip
        cmd = with_cpu_threads(
            apply_hardware_encode(cmd, pixel_format=plan.pixel_format, video_label="video")
        )
        result = run_ffmpeg(cmd)
        if result.returncode:
            raise EncodeFailed(f"CPU title encode failed: {result.stderr[-2000:]}")
    finished = time.perf_counter()
    logger.info(
        "CPU animated titles: synthesis %.2fs; encode %.2fs; %dx%d, %g fps, %.2fs",
        synthesized - started,
        finished - synthesized,
        width,
        height,
        fps,
        duration,
    )
    if frame_progress:
        frame_progress(total_frames, total_frames)
    return output_path
