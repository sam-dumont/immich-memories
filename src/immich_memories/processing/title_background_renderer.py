"""Pre-rendered content backgrounds for the title and ending screens."""

from __future__ import annotations

import logging
import math
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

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

        decoder = make_decoder(
            clip,
            len(clips) - 1,
            target_w,
            target_h,
            fps,
            ctx,
            privacy_mode=self.settings.privacy_mode,
            scale_mode=self.settings.scale_mode or "blur",
            hdr_type=hdr_type,
            from_seconds=min(start, latest),
            spare=Spare(after=after),
        )

        cmd = self._encode_cmd(output_path, target_w, target_h, fps, hdr_type, used)

        def _frames() -> Iterator[memoryview | bytes]:
            # One frame is held at a time: a second of 4K film is over a gigabyte.
            last: bytes | None = None
            written = 0
            for frame in decoder:
                if only_last:
                    last = bytes(frame.data)
                elif written < wanted:
                    yield frame.data
                    written += 1
            if last is not None:
                yield last

        _encode(cmd, _frames(), output_path)
        logger.info(f"Pre-rendered last clip for ending: {output_path}")
        return output_path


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
