"""Rasterize text once and animate with FFmpeg on machines without a rendering GPU."""

from __future__ import annotations

import logging
import math
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageFilter

from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer
from immich_memories.processing.ffmpeg_runner import run_ffmpeg, write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.software_fallback import falls_back_to_software

from .backgrounds import create_background_for_style
from .cpu_animation import text_animation
from .encoding import (
    WORDS_NITS,
    frames_in_film_transfer,
    standalone_title_encoding_plan,
    title_color_filter,
    title_encoder_args,
    words_white,
)
from .redrawn import redrawn
from .renderer_pil import RenderSettings, TitleRenderer
from .styles import TitleStyle

if TYPE_CHECKING:
    from immich_memories.processing.card_joins import StandingWords

logger = logging.getLogger(__name__)

# The words of a card over the film's own pictures stand still: the joins on either side bring them
# up and take them away (`processing.card_joins`). Only a film's title has none before it, and brings its own up.
_TITLE_WORDS_COME = (2 / 30, 14 / 30)
# Words over a picture are white with a soft shadow, as shares of the frame's short side.
_SHADOW_BLUR, _SHADOW_OPACITY = 0.013, 0.45

# WHY 4:2:0 and not RGB: ten-bit RGB is a format FFmpeg's overlay doesn't have.
_FILM_LAYOUT = "yuv420p10le"
# The longest month takes 85% of the width, so the short ones stay large in the same size. On an
# upright film its last letters can be under the buttons of a social app.
_ONE_SIZE_MARGIN = 0.07
_RGB_TO_FILM = "scale=in_range=full:out_color_matrix=bt2020:out_range=tv"


def _still_input(path: Path, duration: float) -> list[str]:
    """A PNG as an FFmpeg input, bounded so the graph finishes without unbounded buffering.

    Its timestamps are whole seconds; round up to cover partial seconds.
    """
    return ["-t", str(math.ceil(duration)), "-loop", "1", "-framerate", "1", "-i", str(path)]


def _film_transfer_input(picture: np.ndarray, path: Path, fps: float) -> list[str]:
    """The picture as one raw 16-bit frame, which the graph repeats."""
    np.rint(picture * 65535).astype("<u2").tofile(path)
    height, width = picture.shape[:2]
    return [
        "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{width}x{height}",
        "-framerate", str(fps), "-i", str(path),
    ]  # fmt: skip


def _with_soft_shadow(plate: Image.Image) -> Image.Image:
    """The words over a blurred shadow of themselves, which keeps them readable on a light sky."""
    alpha = plate.getchannel("A").filter(
        ImageFilter.GaussianBlur(max(1.0, min(plate.size) * _SHADOW_BLUR))
    )
    shadow = Image.new("RGBA", plate.size, (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda value: int(value * _SHADOW_OPACITY)))
    return Image.alpha_composite(shadow, plate)


def _eased_fade(start: float, seconds: float) -> str:
    """A fade in that starts and lands softly.

    WHY the clock: FFmpeg's fade is even, so it runs on eased time and gets the real one back.
    """
    share = f"clip((T-{start})/{seconds},0,1)"
    eased = f"{start}+{seconds}*{share}*{share}*(3-2*{share})"
    return (
        f"settb=AVTB,setpts='if(between(T,{start},{start + seconds}),{eased},T)/TB',"
        f"fade=t=in:st={start}:d={seconds}:alpha=1,setpts=N/FRAME_RATE/TB"
    )


def _words_plate(
    renderer: TitleRenderer, title: str, subtitle: str | None, *, shadow: bool
) -> tuple[Image.Image, tuple[float, float]]:
    """The words on a transparent plate as large as they are, and how far from the middle.

    Settled typography is rasterized once; FFmpeg moves it.
    """
    frame_number = int(10 * renderer.settings.fps)
    plate = renderer.render_frame(
        title, subtitle, frame_number=frame_number, transparent_background=True
    )
    if shadow:
        plate = _with_soft_shadow(plate)
    width, height = plate.size
    left, top, right, bottom = plate.getchannel("A").getbbox() or (0, 0, 1, 1)
    off_centre = ((left + right - width) / 2, (top + bottom - height) / 2)
    return plate.crop((left, top, right, bottom)), off_centre


def standing_words(
    title: str,
    subtitle: str | None,
    style: TitleStyle,
    size: tuple[int, int],
    *,
    transfer: HdrTransfer,
    nits: float = WORDS_NITS,
) -> StandingWords:
    """The words of a card over a picture as `create_title_video` lays them there."""
    # WHY here: OpenCV is not loaded for the fonts, which import this package.
    from immich_memories.processing.card_joins import StandingWords

    settings = RenderSettings(
        *size, animated_background=False,
        hdr=transfer is not HdrTransfer.NONE, white=words_white(transfer, nits),
    )  # fmt: skip
    renderer = TitleRenderer(style, settings, heaviest=True)
    plate, off_centre = _words_plate(renderer, title, subtitle, shadow=True)
    left, top = (
        round((whole - own) / 2 + off)
        for whole, own, off in zip(size, plate.size, off_centre, strict=True)
    )
    return StandingWords(np.asarray(plate), (left, top))


def in_one_size(cards: Sequence[tuple[str, TitleStyle]], size: tuple[int, int]) -> list[TitleStyle]:
    """The styles of these titles, with letters small enough for the longest of them.

    What stands under a title keeps the size it had."""
    settings = RenderSettings(*size, animated_background=False)
    wide = [(title, replace(style, side_margin=_ONE_SIZE_MARGIN)) for title, style in cards]
    fitted = min(
        TitleRenderer(style, settings, heaviest=True).fitted_size(title) for title, style in wide
    )
    # Half a pixel up: the renderer rounds the share down again.
    share = (fitted + 0.5) / size[1]
    return [
        replace(
            style,
            title_size_ratio=share,
            subtitle_size_ratio=style.subtitle_size_ratio * style.title_size_ratio / share,
        )
        for _, style in wide
    ]


def _packed(
    pictures: Iterator[np.ndarray],
    transfer: HdrTransfer,
    fade_frames: float,
    colour: str,
    wide: bool,
) -> Iterator[bytes]:
    """Convert a held frame just once. Bring up HDR pictures in ordinary light before the overlay."""
    from immich_memories.processing.picture_mix import OrdinaryRgb

    hdr = transfer is not HdrTransfer.NONE
    light = OrdinaryRgb(transfer.value) if hdr and fade_frames else None
    scale, dtype = (65535, "<u2") if wide else (255, "u1")
    previous = None
    for at, picture in enumerate(pictures):
        if picture is not previous:
            rgb = np.rint(picture * scale).astype(dtype)
            packed = rgb.tobytes()
            previous = picture
        if light is not None and at < fade_frames:
            yield light.faded(rgb, at / fade_frames, colour).tobytes()
        else:
            yield packed


def _moving_input(
    backdrop: Iterator[np.ndarray],
    fps: float,
    transfer: HdrTransfer,
    opens: float,
    colour: str,
    card: bool,
) -> tuple[list[str], Iterator[bytes], float]:
    """Pipe the backdrop to FFmpeg at its own size. Only a reveal needs full-size frames."""
    first = next(backdrop)
    height, width = first.shape[:2]
    hdr = transfer is not HdrTransfer.NONE
    # Keep the precision of small picture cards. Full-size SDR frames need half the pipe traffic.
    wide = hdr or card
    frames = _packed(chain([first], backdrop), transfer, opens * fps, colour, wide)
    layout = "rgb48le" if wide else "rgb24"
    source = ["-f", "rawvideo", "-pix_fmt", layout, "-s", f"{width}x{height}"]
    # The HDR fade after the overlay reads files. A piped HDR backdrop already has the fade.
    return [*source, "-framerate", str(fps), "-i", "pipe:0"], frames, 0.0 if hdr else opens


def _moving_words(
    style: TitleStyle,
    plate: tuple[int, int],
    off_centre: tuple[float, float],
    fps: float,
    duration: float,
) -> tuple[str, str]:
    """The graph part that brings the words in, moves and fades them, and where they stand."""
    fade_in, fade_out = min(0.5, duration / 3), min(1.0, duration / 3)
    scale, offset_x, offset_y = text_animation(style.animation_preset, duration)
    text = (
        f"[1:v]fps={fps},format=rgba,"
        f"scale=w='max(1,round(iw*{scale}))':h='max(1,round(ih*{scale}))':eval=frame,"
        f"pad={max(2, plate[0] * 2)}:{max(2, plate[1] * 2)}:(ow-iw)/2:(oh-ih)/2:color=black@0:eval=frame,"
        f"fade=t=in:st=0:d={fade_in}:alpha=1,"
        f"fade=t=out:st={duration - fade_out}:d={fade_out}:alpha=1"
    )
    position = (
        f"x='(W-w)/2+({off_centre[0]})*{scale}+{offset_x}':"
        f"y='(H-h)/2+({off_centre[1]})*{scale}+{offset_y}'"
    )
    return text, position


def _still_words(off_centre: tuple[float, float], fps: float, opening: bool) -> tuple[str, str]:
    """The same for words over a picture, which don't move; `opening` ones come up first."""
    text = f"[1:v]fps={fps},format=rgba"
    if opening:
        start, seconds = _TITLE_WORDS_COME
        text += f",{_eased_fade(start, seconds)}"
    return text, f"x='(W-w)/2+({off_centre[0]})':y='(H-h)/2+({off_centre[1]})'"


def _sdr_graph(
    text: str,
    position: str,
    plan: EncodingPlan,
    fps: float,
    fade_in: float,
    fade_out: tuple[float, float],
    fade_color: str,
    moving: tuple[int, int] | None = None,
) -> str:
    """Everything is drawn and faded in 8-bit SDR; the film's transfer comes last."""
    background = f"scale={moving[0]}:{moving[1]}:flags=bicubic" if moving else f"fps={fps}"
    graph = (
        f"[0:v]{background},format=rgb24[bg];{text}[text];[bg][text]overlay={position}:format=rgb"
    )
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
    moving: bool = False,
) -> str:
    """The picture and the text already hold the film's values: ten bits, nothing converted.

    It has no fades: those are mixed in ordinary video's values (`_fading`).
    """
    transfer = plan.target_transfer.value
    tags = f"{get_colorspace_filter(transfer)}:range=tv"
    larger = f"scale={size[0]}:{size[1]}:flags=bicubic," if moving else ""
    held = "" if moving else ",loop=loop=-1:size=1"
    graph = (
        f"[0:v]{larger}{_RGB_TO_FILM},format={_FILM_LAYOUT}{tags}{held},"
        f"trim=duration={duration}[bg];"
        f"{text},{_RGB_TO_FILM},format=yuva420p10le{tags}[text];"
        f"[bg][text]overlay={position}:format=yuv420p10"
    )
    return f"{graph}{tags},format={plan.pixel_format}[video]"


def _fading(
    plan: EncodingPlan,
    size: tuple[int, int],
    fps: float,
    fades: tuple[float, tuple[float, float], str],
) -> Callable[[np.ndarray, int], np.ndarray] | None:
    """Draws the fades of a title that holds an HDR film's values: from its colour, and to it. A card
    over the film's own pictures has none."""
    opens, (closes_at, closes), colour = fades
    if not (opens or closes):
        return None
    # WHY here: OpenCV is not loaded for the fonts, which import this package.
    from immich_memories.processing.join_canvas import Canvas
    from immich_memories.processing.picture_mix import mix
    from immich_memories.processing.streaming_frame_blender import solid_frame

    transfer = plan.target_transfer.value
    canvas = Canvas(*size, fps, transfer=transfer)

    def draw(frame: np.ndarray, at: int) -> np.ndarray:
        second = at / fps
        covered = max(0.0, 1 - second / opens) if opens else 0.0
        if closes:
            covered = max(covered, min(1.0, (second - closes_at) / closes))
        if covered <= 0:
            return frame
        out = np.empty_like(frame)
        mix(frame, solid_frame(frame, colour, transfer), covered, out, canvas)
        return out

    return draw


def _graph(
    words: tuple[str, str],
    plan: EncodingPlan,
    size: tuple[int, int],
    fps: float,
    duration: float,
    fades: tuple[float, tuple[float, float], str],
    moves: bool,
    in_film_transfer: bool,
) -> str:
    text, position = words
    opens, closes, colour = fades
    if in_film_transfer:
        return _film_transfer_graph(text, position, plan, size, fps, duration, moves)
    return _sdr_graph(text, position, plan, fps, opens, closes, colour, size if moves else None)


def _still_background(
    still: np.ndarray, path: Path, fps: float, duration: float, in_film_transfer: bool
) -> list[str]:
    if in_film_transfer:
        return _film_transfer_input(still, path, fps)
    Image.fromarray((still * 255).astype(np.uint8)).save(path)
    return _still_input(path, duration)


def _encode(
    reads: list[str],
    graph: str,
    frames: Iterator[bytes] | None,
    fading: Callable[[np.ndarray, int], np.ndarray] | None,
    output_path: Path,
    size: tuple[int, int],
    length: tuple[int, float, float],
    plan: EncodingPlan,
) -> None:
    """Write the title, each frame as `fading` draws it if there is one."""
    _, duration, fps = length
    if fading is not None:
        shown = [
            "ffmpeg", "-v", "error", *reads, "-filter_complex", graph, "-map", "[video]",
            "-t", str(duration), "-r", str(fps),
        ]  # fmt: skip
        redrawn(shown, fading, output_path, size, length, plan, "title")
        return
    cmd = [
        "ffmpeg", "-y", *reads,
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration}",
        "-filter_complex", graph, "-map", "[video]", "-map", "2:a",
        *title_encoder_args(plan), "-c:a", "aac", "-b:a", "128k",
        "-t", str(duration), "-r", str(fps), "-movflags", "+faststart", str(output_path),
    ]  # fmt: skip
    cmd = with_cpu_threads(
        apply_hardware_encode(cmd, pixel_format=plan.pixel_format, video_label="video")
    )
    if frames is None:
        result = run_ffmpeg(cmd)
        failed, said = result.returncode, result.stderr
    else:
        failed, said = write_frames_to_ffmpeg(cmd, frames)
    if failed:
        raise EncodeFailed(f"CPU title encode failed: {said[-2000:]}")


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
    backdrop: Callable[[], Iterator[np.ndarray]] | None = None,
    opening: bool | None = None,
    nits: float = WORDS_NITS,
) -> Path:
    """Draw the letters once and let FFmpeg put them over a still or moving picture.

    The resolved encoding plan owns codec, transfer, hardware upload, frame rate and
    silent audio.
    `frame_transfer` is what the background is in, as in `create_title_video_gpu`.
    `backdrop` supplies the moving background. Picture cards pass `opening` (True on the
    first card) to use heavy, standing letters with a shadow. Other titles animate the words.
    `nits` is how light the letters are in frames that hold an HDR film's own values.
    """
    started = time.perf_counter()
    plan = encoding_plan or standalone_title_encoding_plan()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    total_frames = int(duration * fps)
    if frame_progress:
        frame_progress(0, total_frames)

    moves = backdrop is not None
    card = opening is not None
    # A card's moving backdrop takes the picture's place; its words are drawn without it.
    still = np.zeros((1, 1, 3), np.float32) if background_image is None else background_image
    if background_image is None and not moves:
        frame_transfer = HdrTransfer.NONE
        background = create_background_for_style(
            width, height, style.background_type, style.background_colors, style.background_angle
        ).convert("RGB")
        background_image = still = np.asarray(background, dtype=np.float32) / 255.0
    in_film_transfer = frames_in_film_transfer(plan, frame_transfer)
    white = words_white(frame_transfer if in_film_transfer else HdrTransfer.NONE, nits)

    plate, off_centre = _words_plate(
        TitleRenderer(
            style,
            RenderSettings(width, height, fps, duration, False, plan.hdr, white),
            background_image=background_image,
            heaviest=card,
        ),
        title,
        subtitle,
        shadow=card,
    )

    with tempfile.TemporaryDirectory(prefix="title-plates-", dir=output_path.parent) as scratch:
        plate_path = Path(scratch) / "text.png"

        background_path = Path(scratch) / "background.png"
        opens = min(0.8, duration / 3) * fade_from_white
        frames: Iterator[bytes] | None = None
        if backdrop is None:
            background_input = _still_background(
                still, background_path, fps, duration, in_film_transfer
            )
        else:
            background_input, frames, opens = _moving_input(
                backdrop(), fps, frame_transfer, opens, fade_color, card
            )
        plate.save(plate_path)
        synthesized = time.perf_counter()
        text, position = (
            _still_words(off_centre, fps, opening)
            if opening is not None
            else _moving_words(style, plate.size, off_centre, fps, duration)
        )
        ends = min(1.5, duration) * fade_to_white
        closes = (duration - ends, ends)
        size, fades = (width, height), (opens, closes, fade_color)
        graph = _graph((text, position), plan, size, fps, duration, fades, moves, in_film_transfer)
        reads = [
            "-filter_complex_threads", "1", *background_input, *_still_input(plate_path, duration),
        ]  # fmt: skip
        length = (math.ceil(duration * fps - 1e-6), duration, fps)
        drawn = _fading(plan, size, fps, fades) if in_film_transfer else None
        _encode(reads, graph, frames, drawn, output_path, size, length, plan)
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
