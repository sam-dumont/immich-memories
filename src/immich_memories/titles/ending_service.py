"""Endings drawn without a rendering GPU, by FFmpeg.

`create_from_clip` is the film's own ending: the last picture softens and goes to the fade
colour (`ending_timing` holds the curves). `create_ending_video` fades a plain background,
for an ending with no clip behind it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import numpy as np

from immich_memories.ending_timing import FADE_FROM, SOFT_BY, motion_shape, smooth
from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import (
    read_frames_from_ffmpeg,
    run_ffmpeg,
    write_frames_to_ffmpeg,
)
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.hdr_utilities import WHITE_10BIT, get_colorspace_filter
from immich_memories.processing.soft_look import BLUR
from immich_memories.processing.software_fallback import falls_back_to_software

from .encoding import title_color_filter, title_encoder_args
from .styles import TitleStyle

logger = logging.getLogger(__name__)

# The blur runs on a copy this many times smaller: it holds no detail to lose.
BLUR_DOWNSCALE = 8
# The GPU renderer's blur: a radius of a tenth of the height, three sigmas wide.
BLUR_RADIUS_SHARE = 0.10


def blur_sigma(height: int) -> float:
    """The GPU renderer's blur for this height, on the copy that is `BLUR_DOWNSCALE` smaller."""
    return max(1, int(height * BLUR_RADIUS_SHARE)) / 3 / BLUR_DOWNSCALE


def _moving_picture(borrowed: float, duration: float, soft_by: float) -> str:
    """The `setpts` expression that shows each source frame when `source_seconds` reaches it."""
    full_speed, slowing, left, exponent = motion_shape(borrowed, duration, soft_by)
    if not slowing:
        return "PTS"
    slowed = f"(T-{full_speed:.6f})/{left:.6f}"
    late = f"{full_speed:.6f}+{slowing:.6f}*(1-pow(max(0,1-{slowed}),{1 / exponent:.6f}))"
    return f"'if(lte(T,{full_speed:.6f}),PTS,({late})/TB)'"


def _share_over_time(
    start: float, end: float, frames: int, fps: float, size: tuple[int, int], layout: str
) -> str:
    """A mask stream, every pixel `smooth((progress - start) / (end - start))` of full scale.

    WHY a mask: `blend` takes one opacity for the whole stream, and changing it with
    `sendcmd` missed frames when FFmpeg passed a run of them at once.
    """
    full = 1023 if "10le" in layout else 255
    whole = max(1, frames - 1) / fps
    t = f"clip((T/{whole:.6f}-{start})/{end - start:.6f},0,1)"
    share = f"'{full}*{t}*{t}*(3-2*{t})'"
    return (
        f"color=c=black:s=16x16:r={fps},{layout},"
        f"geq=lum={share}:cb={share}:cr={share},scale={size[0]}:{size[1]}:flags=neighbor"
    )


def _encode_frames(cmd: list[str], frames: Iterable[bytes]) -> None:
    returncode, said = write_frames_to_ffmpeg(cmd, frames)
    if returncode != 0:
        raise EncodeFailed(f"The ending could not be encoded: {said[-2000:]}")


class EndingService:
    """Generates ending videos with fade-to-color effect."""

    def __init__(self, style: TitleStyle) -> None:
        self.style = style

    @falls_back_to_software
    def create_from_clip(
        self,
        clip_path: Path,
        output_path: Path,
        fade_color: str,
        width: int,
        height: int,
        duration: float,
        fps: float,
        encoding_plan: EncodingPlan,
    ) -> None:
        """The last picture plays on while it softens and goes to the fade colour.

        With `fade_color` "blur" there is no colour to go to: it stays sharp for a moment, then
        goes out of focus until the last frame.

        `clip_path` is the last clip's borrowed end, already on the film's canvas and in its
        transfer, so the first frame follows the clip's last one with nothing converted.
        """
        from immich_memories.processing.clip_probing import probe_format_duration

        frames = int(duration * fps)
        borrowed = probe_format_duration(clip_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if fade_color == BLUR:
            self._out_of_focus(
                clip_path, output_path, (width, height), (frames, duration, fps), borrowed,
                encoding_plan,
            )  # fmt: skip
            return
        ten_bit = encoding_plan.hdr
        transfer = encoding_plan.target_transfer.value if ten_bit else "sdr"
        layout = "yuv420p10le" if ten_bit else "yuv420p"
        luma = WHITE_10BIT[transfer] if fade_color != "black" else 64
        neutral = 512
        if not ten_bit:
            luma, neutral = luma // 4, neutral // 4
        sigma = blur_sigma(height)
        small = (max(2, width // BLUR_DOWNSCALE), max(2, height // BLUR_DOWNSCALE))
        size = (width, height)
        # WHY every stream carries the film's tags: scale converts between two that differ,
        # and a mask read as a colour comes out clipped.
        tagged = f"format={layout}{get_colorspace_filter(transfer)}:range=tv"
        soft_mask = _share_over_time(0.0, SOFT_BY, frames, fps, size, tagged)
        colour_mask = _share_over_time(FADE_FROM, 1.0, frames, fps, size, tagged)
        graph = (
            f"[0:v]setpts={_moving_picture(borrowed, duration, SOFT_BY)},fps={fps},"
            f"tpad=stop_mode=clone:stop=-1,trim=end_frame={frames},{tagged},"
            "split[sharp][copy];"
            f"[copy]scale={small[0]}:{small[1]}:flags=area,gblur=sigma={sigma:.3f},"
            f"scale={width}:{height}:flags=bicubic,{tagged}[soft];"
            f"{soft_mask}[softening];[sharp][soft][softening]maskedmerge[softened];"
            f"color=c=black:s={width}x{height}:r={fps},{tagged},"
            f"lutyuv=y={luma}:u={neutral}:v={neutral}[colour];"
            f"{colour_mask}[fading];[softened][colour][fading]maskedmerge"
            f",format={encoding_plan.pixel_format}[video]"
        )
        cmd = [
            "ffmpeg", "-y", "-i", str(clip_path),
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration}",
            "-filter_complex", graph, "-map", "[video]", "-map", "1:a",
            *title_encoder_args(encoding_plan), "-c:a", "aac", "-b:a", "128k",
            "-frames:v", str(frames), "-t", str(duration), "-r", str(fps),
            "-movflags", "+faststart", str(output_path),
        ]  # fmt: skip
        cmd = apply_hardware_encode(
            cmd, pixel_format=encoding_plan.pixel_format, video_label="video"
        )
        result = run_ffmpeg(with_cpu_threads(cmd))
        if result.returncode != 0:
            raise EncodeFailed(f"The ending could not be encoded: {result.stderr[-2000:]}")

    def _out_of_focus(
        self,
        clip_path: Path,
        output_path: Path,
        size: tuple[int, int],
        length: tuple[int, float, float],
        borrowed: float,
        plan: EncodingPlan,
    ) -> None:
        """The ending without a colour, drawn frame by frame: FFmpeg's blur can't grow."""
        # WHY here: OpenCV is not loaded for the fonts, which import this package.
        from immich_memories.titles.last_picture import LastPicture

        (width, height), (frames, duration, fps) = size, length
        transfer = plan.target_transfer.value if plan.hdr else "sdr"
        layout = "yuv420p10le" if plan.hdr else "yuv420p"
        tagged = f"format={layout}{get_colorspace_filter(transfer)}:range=tv"
        reads = [
            "ffmpeg", "-v", "error", "-i", str(clip_path), "-an", "-vf",
            f"setpts={_moving_picture(borrowed, duration, 1.0)},fps={fps},"
            f"tpad=stop_mode=clone:stop=-1,trim=end_frame={frames},{tagged}",
            "-f", "rawvideo", "-pix_fmt", layout, "pipe:1",
        ]  # fmt: skip
        writes = [
            "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", layout, "-s", f"{width}x{height}",
            "-r", str(fps), "-i", "pipe:0",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration}",
            "-filter_complex", f"[0:v]{tagged},format={plan.pixel_format}[video]",
            "-map", "[video]", "-map", "1:a",
            *title_encoder_args(plan), "-c:a", "aac", "-b:a", "128k",
            "-frames:v", str(frames), "-t", str(duration), "-r", str(fps),
            "-movflags", "+faststart", str(output_path),
        ]  # fmt: skip
        writes = apply_hardware_encode(writes, pixel_format=plan.pixel_format, video_label="video")
        picture = LastPicture(width, height, plan.target_transfer)
        pixel = np.dtype("<u2" if plan.hdr else "u1")
        read = read_frames_from_ffmpeg(
            with_cpu_threads(reads), width * height * 3 // 2 * pixel.itemsize
        )
        # Closed here, not when it is collected: a failed encode must end the reader too.
        with closing(read):
            drawn = (
                picture.draw(np.frombuffer(frame, pixel), at / frames).tobytes()
                for at, frame in enumerate(read)
            )
            _encode_frames(with_cpu_threads(writes), drawn)

    @falls_back_to_software
    def create_ending_video(
        self,
        output_path: Path,
        fade_to_color: tuple[int, int, int],
        width: int,
        height: int,
        duration: float,
        fps: float,
        encoding_plan: EncodingPlan,
    ) -> None:
        """Create ending video with fade to specified color.

        Memory-optimized: streams frames directly to FFmpeg instead of
        saving to disk (~100MB vs ~2-3GB for 4K video).
        """
        try:
            from PIL import Image
        except ImportError:
            raise ImportError("PIL/Pillow is required for ending screen generation")

        from .backgrounds import create_background_for_style

        total_frames = int(duration * fps)

        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Build FFmpeg command -- same pattern as kernel_video.py (intro)
        # to ensure it uses the same codec and color contract as every title clip.
        encoder_args = title_encoder_args(encoding_plan)
        cmd = [
            "ffmpeg",
            "-y",
            # Input: raw RGB frames from stdin
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-s",
            f"{width}x{height}",
            "-pix_fmt",
            "rgb24",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
            # Add silent audio track (required for assembly compatibility)
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=48000:cl=stereo:d={duration}",
            "-vf",
            title_color_filter(encoding_plan),
            # Video encoding follows the resolved output contract.
            *encoder_args,
            # Audio encoding
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_path),
        ]

        cmd = with_cpu_threads(apply_hardware_encode(cmd, pixel_format=encoding_plan.pixel_format))

        # Create base background (same as title but no text)
        base_bg = create_background_for_style(
            width,
            height,
            self.style.background_type,
            self.style.background_colors,
            self.style.background_angle,
        )

        # Ensure RGB mode for raw video encoding
        if base_bg.mode != "RGB":
            base_bg = base_bg.convert("RGB")

        # Create solid color frame for fade target
        solid_color = Image.new("RGB", (width, height), fade_to_color)

        _encode_frames(
            cmd,
            (
                Image.blend(base_bg, solid_color, smooth(i / max(1, total_frames - 1))).tobytes()
                for i in range(total_frames)
            ),
        )
