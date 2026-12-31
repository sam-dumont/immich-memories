"""Pre-rendered content backgrounds for the title and ending screens."""

from __future__ import annotations

import logging
import math
import subprocess
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

import cv2
import numpy as np

from immich_memories.ending_timing import BORROWED_SECONDS, CLOSING_SECONDS, smooth
from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
from immich_memories.processing.encoding_plan import (
    EncodingPlan,
    HdrTransfer,
    intermediate_encoding_plan,
)
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.ffmpeg_runner import AssemblyContext, write_frames_to_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.join_canvas import Canvas, small_rgb
from immich_memories.processing.join_spares import Spare
from immich_memories.processing.software_fallback import encoding_in_software_on_failure

logger = logging.getLogger(__name__)

_Read = TypeVar("_Read")

# Read back this far when the ending only holds the last picture, or the file ends early.
_LAST_PICTURE_SECONDS = 0.5


class TitleBackgroundRenderer:
    """Renders the content clips that the title and ending screens reveal into.

    The title screen deblurs out of the first clip and the ending plays on from
    the last one, so both need that clip already put through the assembly pipeline — same rotation, same scale mode, same HDR
    conversion, same canvas.
    """

    def __init__(self, settings: AssemblySettings, prober: FFmpegProber) -> None:
        self.settings = settings
        self.prober = prober

    def _encode_cmd(
        self,
        output_path: Path,
        target_w: int,
        target_h: int,
        fps: int,
        hdr_type: str | None,
        plan: EncodingPlan,
    ) -> list[str]:
        """Build the rawvideo-to-file command both pre-renders encode with."""
        from immich_memories.processing.clip_encoder import encoder_args_for_plan

        encoder_args = encoder_args_for_plan(plan)
        pix_fmt = "yuv420p10le" if hdr_type else "rgb24"
        # WHY: rawvideo pipe strips color metadata — must tag input explicitly
        input_color_args: list[str] = []
        if hdr_type:
            input_color_args = [
                "-color_range",
                "tv",
                "-color_primaries",
                "bt2020",
                "-color_trc",
                ("smpte2084" if plan.target_transfer is HdrTransfer.PQ else "arib-std-b67"),
                "-colorspace",
                "bt2020nc",
            ]
        cmd = [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", pix_fmt,
            "-s", f"{target_w}x{target_h}", "-r", str(fps),
            *input_color_args,
            "-i", "pipe:0",
            "-vf", get_colorspace_filter(hdr_type or "sdr").removeprefix(","),
            *encoder_args,
            "-an", "-movflags", "+faststart",
            str(output_path),
        ]  # fmt: skip
        return with_cpu_threads(apply_hardware_encode(cmd, pixel_format=plan.pixel_format))

    def render_first_clip(
        self,
        clips: list[AssemblyClip],
        output_dir: Path,
        target_w: int,
        target_h: int,
        fps: int,
        hdr_type: str | None,
        seconds: float = 0.5,
    ) -> Path | None:
        """Pre-render the first clip's opening `seconds` through the SAME assembly pipeline.

        Uses FrameDecoder (the streaming assembler's decoder) with identical
        filters: rotation, scale_mode, HDR conversion, resolution. This
        guarantees the title background matches the clip it reveals into —
        no orientation guessing, no resolution guessing.
        """
        if not clips:
            return None

        from immich_memories.processing.assembly_engine import (
            create_assembly_context,
        )

        ctx = create_assembly_context(
            self.settings, self.prober, clips, target_w, target_h, announce_mixed_hdr=False
        )
        return self._pre_rendered(
            "first",
            ctx,
            lambda attempt, used: self._render_first_clip(
                clips, output_dir, target_w, target_h, fps, hdr_type, seconds, attempt, used
            ),
        )

    def _pre_rendered(
        self,
        which: str,
        ctx: AssemblyContext,
        render: Callable[[AssemblyContext, EncodingPlan], Path],
    ) -> Path | None:
        """The clip a render makes, in software where the hardware fails; None when nothing can."""
        # The title decodes this pre-render again: an intermediate (#2709).
        plan = intermediate_encoding_plan(self.settings.encoding_plan)
        try:
            return encoding_in_software_on_failure(
                plan,
                lambda used: decoding_in_software_on_failure(
                    ctx, lambda attempt: render(attempt, used)
                ),
            )
        except (EncodeFailed, OSError, subprocess.SubprocessError, ValueError) as e:
            logger.warning("Failed to pre-render the %s clip: %s", which, e, exc_info=True)
        return None

    def _render_first_clip(
        self,
        clips: list[AssemblyClip],
        output_dir: Path,
        target_w: int,
        target_h: int,
        fps: int,
        hdr_type: str | None,
        seconds: float,
        ctx: AssemblyContext,
        used: EncodingPlan,
    ) -> Path:
        from immich_memories.processing.streaming_frame_decoder import make_decoder

        plan = self.settings.encoding_plan
        output_path = output_dir / f"first_clip_processed.{plan.container}"

        # WHY: make_decoder applies the EXACT same filter chain as the
        # streaming assembler: rotation, scale_mode (blur bg), HDR conversion,
        # resolution, fps, SAR. The output is pixel-identical to what the
        # assembler will produce for this clip.
        decoder = make_decoder(
            clips[0],
            0,
            target_w,
            target_h,
            fps,
            ctx,
            privacy_mode=self.settings.privacy_mode,
            scale_mode=self.settings.scale_mode or "blur",
            hdr_type=hdr_type,
        )

        cmd = self._encode_cmd(output_path, target_w, target_h, fps, hdr_type, used)

        frame_count = 0

        def _frames() -> Iterator[memoryview]:
            nonlocal frame_count
            # WHY ceil: the clip resumes at the first frame at or after
            # `seconds`, so the title must end on the frame just before it.
            max_frames = max(1, math.ceil(fps * seconds - 1e-9))
            for frame in decoder:
                if frame_count >= max_frames:
                    break
                yield frame.data
                frame_count += 1

        _encode(cmd, _frames(), output_path)
        logger.info(
            f"Pre-rendered first clip ({frame_count} frames, {target_w}x{target_h}): {output_path}"
        )
        return output_path

    def render_last_clip(
        self,
        clips: list[AssemblyClip],
        output_dir: Path,
        target_w: int,
        target_h: int,
        fps: int,
        hdr_type: str | None,
        seconds: float,
        plays_on: float = 0.0,
    ) -> Path | None:
        """Pre-render the last clip's final `seconds`, or its last picture when that is none.

        `plays_on` adds that many seconds of its file past its end.
        """
        if not clips:
            return None

        from immich_memories.processing.assembly_engine import create_assembly_context

        ctx = create_assembly_context(
            self.settings, self.prober, clips, target_w, target_h, announce_mixed_hdr=False
        )
        lengths = seconds, plays_on
        return self._pre_rendered(
            "last",
            ctx,
            lambda attempt, used: self._render_last_clip(
                clips, output_dir, target_w, target_h, fps, hdr_type, lengths, attempt, used
            ),
        )

    def decoded_seconds(self, clip: AssemblyClip) -> float:
        """How much picture the clip has; its file can end before its nominal duration."""
        from immich_memories.processing.probe_cache import ProbeError

        try:
            probe = self.prober.probe_cache.get(clip.path)
        except (ProbeError, OSError, ValueError, AttributeError):
            return clip.duration
        lengths = [d for d in (probe.duration_seconds, probe.video_duration_seconds) if d > 0]
        if not lengths:
            return clip.duration
        return min(clip.duration, min(lengths) - clip.input_seek)

    def _render_last_clip(
        self,
        clips: list[AssemblyClip],
        output_dir: Path,
        target_w: int,
        target_h: int,
        fps: int,
        hdr_type: str | None,
        lengths: tuple[float, float],
        ctx: AssemblyContext,
        used: EncodingPlan,
    ) -> Path:
        from immich_memories.processing.streaming_frame_decoder import make_decoder

        clip = clips[-1]
        seconds, plays_on = lengths
        # The clip plays int((duration - seconds) * fps) frames: the ending's first is the next.
        start = int((clip.duration - seconds) * fps) / fps
        after = int(plays_on * fps + 1e-6)
        wanted = max(1, round(seconds * fps) + after)
        latest = max(0.0, self.decoded_seconds(clip) - _LAST_PICTURE_SECONDS)
        only_last = seconds <= 0 or start > latest
        plan = self.settings.encoding_plan
        output_path = output_dir / f"last_clip_processed.{plan.container}"

        def decoded(index: int, skip: float, spare: int = 0) -> Iterator[np.ndarray]:
            return iter(
                make_decoder(
                    clips[index],
                    index,
                    target_w,
                    target_h,
                    fps,
                    ctx,
                    privacy_mode=self.settings.privacy_mode,
                    scale_mode=self.settings.scale_mode or "blur",
                    hdr_type=hdr_type,
                    from_seconds=skip,
                    spare=Spare(after=spare),
                )
            )

        def nearby_frame(index: int) -> np.ndarray | None:
            skip = max(0.0, self.decoded_seconds(clips[index]) - _LAST_PICTURE_SECONDS)
            try:
                return next(decoded(index, skip), None)
            except (OSError, ValueError, subprocess.SubprocessError):
                return None

        frames = decoded(len(clips) - 1, min(start, latest), after)
        if only_last:
            frames = iter(deque(frames, maxlen=1))
        canvas = Canvas(target_w, target_h, fps, transfer=hdr_type)
        cmd = self._encode_cmd(output_path, target_w, target_h, fps, hdr_type, used)
        drawn = _ending_frames(frames, clips, canvas, nearby_frame, seconds, wanted)
        _encode(cmd, (frame.data for frame in drawn), output_path)
        logger.info(f"Pre-rendered last clip for ending: {output_path}")
        return output_path


def _light(frame: np.ndarray, canvas: Canvas) -> np.ndarray:
    from immich_memories.processing.film_light import as_video

    rgb = as_video(np.clip(small_rgb(frame, canvas), 0, 1), canvas.transfer)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) * 255


def _nearby_picture(
    first: np.ndarray,
    clips: list[AssemblyClip],
    canvas: Canvas,
    read: Callable[[int], np.ndarray | None],
) -> np.ndarray | None:
    from immich_memories.analysis.reading.annotation_lines import DARK_BRIGHTNESS
    from immich_memories.processing.card_joins import LIGHTEST

    last = clips[-1]
    if not last.is_photo or last.cells or last.moments or last.extra:
        return None
    # Keep a night scene with a lit subject. Only look back when even the lightest
    # tenth of the picture starts below the editor's DARK level.
    if np.percentile(_light(first, canvas), LIGHTEST) >= DARK_BRIGHTNESS:
        return None
    ago = last.duration
    for index in reversed(range(len(clips) - 1)):
        clip = clips[index]
        if ago > CLOSING_SECONDS or clip.is_title_screen:
            break
        ago += clip.duration
        if clip.extra or clip.moments or clip.cells:
            continue
        picture = read(index)
        if picture is not None and _light(picture, canvas).mean() >= DARK_BRIGHTNESS:
            return picture
    return None


def _ending_frames(
    frames: Iterator[np.ndarray],
    clips: list[AssemblyClip],
    canvas: Canvas,
    read: Callable[[int], np.ndarray | None],
    seconds: float,
    wanted: int,
) -> Iterator[np.ndarray]:
    """A starred or requested still belongs in the cut even when too dark to hold.
    Play its tail as usual, dissolving into a nearby picture for the hold and fade.
    """
    from itertools import chain, islice

    from immich_memories.processing.picture_mix import mix

    first = next(frames, None)
    if first is None:
        return
    nearby = _nearby_picture(first, clips, canvas, read)
    tail = islice(chain([first], frames), wanted)
    if nearby is None:
        yield from tail
        return
    count = max(2, round((seconds or BORROWED_SECONDS) * canvas.fps))
    out = np.empty_like(first)
    frame = first
    for index in range(count):
        frame = next(tail, frame)
        mix(frame, nearby, smooth(index / (count - 1)), out, canvas)
        yield out


def _encode(cmd: list[str], frames: Iterator[memoryview | bytes], output_path: Path) -> None:
    returncode, stderr = write_frames_to_ffmpeg(cmd, frames)
    if returncode != 0 or not output_path.exists():
        raise EncodeFailed(f"The pre-render could not be encoded: {stderr[-400:]}")


def decoding_in_software_on_failure(
    ctx: AssemblyContext, render: Callable[[AssemblyContext], _Read]
) -> _Read:
    """Render with the context's hardware decoding, and again in software if that fails."""
    from immich_memories.processing.streaming_frame_decoder import HardwareDecodeFailed

    try:
        return render(ctx)
    except HardwareDecodeFailed:
        if ctx.decode_capabilities is None:
            raise
        logger.warning("Hardware decoding failed; pre-rendering the clip in software")
        return render(replace(ctx, decode_capabilities=None))
