"""Clip extraction and trimming."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from immich_memories.config.loader import Config
from immich_memories.processing.clip_probing import (
    get_video_codec,
    get_video_duration,
)
from immich_memories.processing.clip_transitions import TRANSITION_BUFFER
from immich_memories.processing.ffmpeg_runner import ffmpeg_error_excerpt
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware import (
    HWAccelCapabilities,
    detect_hardware_acceleration,
    get_ffmpeg_encoder,
    get_ffmpeg_hwaccel_args,
)
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.hdr_utilities import (
    detect_hdr_type,
    get_colorspace_filter,
    get_hdr_conversion_filter,
)
from immich_memories.processing.preparation_fallbacks import note_fallback
from immich_memories.security import private_temp_dir, validate_video_path

logger = logging.getLogger(__name__)

# WHY: Intermediates must be near-lossless to avoid double compression.
# The user's quality preset only applies to the final assembly output.
_INTERMEDIATE_CRF = 8


def _get_hw_caps() -> HWAccelCapabilities:
    """The configured backend, or what took over from a dead pin; detection caches it."""
    return detect_hardware_acceleration()


def _publish_whole(output_path: Path, write: Callable[[Path], None]) -> None:
    """Have `write` produce the clip under a private name, then rename it into place.

    WHY (#2348): a clip of the same name in the shared scratch is reused as
    finished. A killed or timed-out FFmpeg left one with no moov atom there, and
    the next run's film failed reading it. A rename is atomic, so the name only
    ever holds a whole clip.
    """
    partial = output_path.with_name(
        f"{output_path.stem}.{uuid.uuid4().hex[:8]}.partial{output_path.suffix}"
    )
    try:
        write(partial)
        partial.replace(output_path)
    finally:
        partial.unlink(missing_ok=True)


@dataclass
class ClipSegment:
    """A segment of a video clip to use."""

    source_path: Path
    start_time: float
    end_time: float
    asset_id: str
    score: float = 0.0
    output_path: Path | None = None

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time

    def to_dict(self) -> dict:
        return {
            "source_path": str(self.source_path),
            "start_time": self.start_time,
            "end_time": self.end_time,
            "asset_id": self.asset_id,
            "score": self.score,
            "output_path": str(self.output_path) if self.output_path else None,
        }


class ClipExtractor:
    """Extract and process video clips."""

    def __init__(self, output_dir: Path | None = None, *, config: Config):
        self._config = config

        if output_dir is None:
            output_dir = private_temp_dir("clips")
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def extract(
        self,
        segment: ClipSegment,
        reencode: bool = False,
        progress_callback: Callable[[float], None] | None = None,
        with_buffer: bool = False,
        buffer_seconds: float = TRANSITION_BUFFER,
        buffer_start: bool | None = None,
        buffer_end: bool | None = None,
    ) -> Path:
        """Extract a clip segment from a video.

        Args:
            segment: Clip segment to extract.
            reencode: If True, re-encode the video (slower but more compatible).
            progress_callback: Optional callback for progress updates.
            with_buffer: If True, add buffer footage before/after for transitions.
            buffer_seconds: Amount of buffer to add (default 0.5s each side).
            buffer_start: If True, add buffer at start. Overrides with_buffer.
            buffer_end: If True, add buffer at end. Overrides with_buffer.

        Returns:
            Path to the extracted clip.
        """
        if not segment.source_path.exists():
            raise FileNotFoundError(f"Source video not found: {segment.source_path}")

        reencode = _resolve_reencode(segment.source_path, reencode)
        add_start_buffer = buffer_start if buffer_start is not None else with_buffer
        add_end_buffer = buffer_end if buffer_end is not None else with_buffer

        if add_start_buffer or add_end_buffer:
            extraction_segment, output_filename = self._make_buffered_segment(
                segment, add_start_buffer, add_end_buffer, buffer_seconds
            )
        else:
            output_filename = (
                f"{segment.asset_id}_{segment.start_time:.1f}_{segment.end_time:.1f}.mp4"
            )
            extraction_segment = segment

        output_path = (self.output_dir / output_filename).with_suffix(
            _clip_suffix(segment.source_path, reencode)
        )

        if output_path.exists():
            logger.debug(f"Clip already exists: {output_path}")
            segment.output_path = output_path
            return output_path

        if reencode:
            _publish_whole(
                output_path,
                lambda path: self._extract_with_reencode(
                    extraction_segment, path, progress_callback
                ),
            )
        else:
            _publish_whole(output_path, lambda path: self._extract_copy(extraction_segment, path))

        segment.output_path = output_path
        return output_path

    def _make_buffered_segment(
        self,
        segment: ClipSegment,
        add_start_buffer: bool,
        add_end_buffer: bool,
        buffer_seconds: float,
    ) -> tuple[ClipSegment, str]:
        """Create a buffered segment and filename for transition extraction.

        Args:
            segment: Original clip segment.
            add_start_buffer: Whether to add buffer at start.
            add_end_buffer: Whether to add buffer at end.
            buffer_seconds: Amount of buffer in seconds.

        Returns:
            Tuple of (buffered_segment, output_filename).
        """
        video_duration = get_video_duration(segment.source_path)

        buffered_start = (
            max(0, segment.start_time - buffer_seconds) if add_start_buffer else segment.start_time
        )

        if add_end_buffer:
            buffered_end = (
                min(video_duration, segment.end_time + buffer_seconds)
                if video_duration > 0
                else segment.end_time + buffer_seconds
            )
        else:
            buffered_end = segment.end_time

        buffered_segment = ClipSegment(
            source_path=segment.source_path,
            start_time=buffered_start,
            end_time=buffered_end,
            asset_id=segment.asset_id,
            score=segment.score,
        )
        buffer_suffix = f"_b{int(add_start_buffer)}{int(add_end_buffer)}"
        output_filename = (
            f"{segment.asset_id}_{buffered_start:.1f}_{buffered_end:.1f}{buffer_suffix}.mp4"
        )
        return buffered_segment, output_filename

    def _extract_copy(self, segment: ClipSegment, output_path: Path) -> None:
        """Copy a window's packets; the container's edit list starts it on the window.

        WHY (#3153): a copy can only start on the keyframe before the window, so the
        frames up to the window come along with negative timestamps. Left as they are,
        the muxer writes an edit list that skips them, and FFmpeg decodes from the
        window's first frame with its sound in step. `-avoid_negative_ts make_zero`
        shifted them to zero instead: every film played up to a GOP early, and the
        sound trailed the picture by the B-frame delay.
        """
        validate_video_path(segment.source_path, must_exist=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            str(segment.start_time),
            "-i",
            str(segment.source_path),
            "-t",
            str(segment.duration),
            "-c",
            "copy",
            str(output_path),
        ]

        logger.debug(f"Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

        if result.returncode != 0:
            logger.error(f"FFmpeg error: {result.stderr}")
            raise RuntimeError(f"Failed to extract clip: {ffmpeg_error_excerpt(result.stderr)}")

    # =========================================================================
    # Encoding (from ClipEncodingMixin)
    # =========================================================================

    def _build_reencode_command(
        self,
        segment: ClipSegment,
        output_path: Path,
        hw_caps: HWAccelCapabilities | None,
        lossless: bool = False,
    ) -> list[str]:
        validate_video_path(segment.source_path, must_exist=True)

        config = self._config
        codec = "h264" if config.output.codec in ("h264", "h265") else "h264"

        cmd = ["ffmpeg", "-y"]

        # Add hardware decode args if available
        if hw_caps and hw_caps.has_decoding and config.hardware.gpu_decode:
            hwaccel_args = get_ffmpeg_hwaccel_args(
                hw_caps,
                operation="decode",
                codec=codec,
                for_software_filters=config.tier == "basic",
            )
            cmd.extend(hwaccel_args)

        # Input seeking and file
        cmd.extend(["-ss", str(segment.start_time)])
        cmd.extend(["-i", str(segment.source_path)])
        cmd.extend(["-t", str(segment.duration)])

        if config.tier == "basic":
            # Fit the displayed orientation before tone mapping allocates float RGB frames.
            filters = (
                "scale=w='if(gte(iw,ih),min(iw,1920),min(iw,1080))':"
                "h='if(gte(iw,ih),min(ih,1080),min(ih,1920))':"
                "force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
                + get_hdr_conversion_filter(
                    detect_hdr_type(segment.source_path), "sdr", required=True
                )
                + get_colorspace_filter("sdr")
            )
            cmd.extend(["-vf", filters])

        # Get encoder and its args
        if lossless:
            # A cut the film encodes again adds no loss of its own (#2692).
            cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-qp", "0"])
        else:
            self._append_encoder_args(cmd, hw_caps, codec, config)

        # Audio encoding (always software, very fast)
        cmd.extend(["-c:a", "aac", "-b:a", "128k"])

        # Output options
        cmd.extend(["-movflags", "+faststart"])
        cmd.append(str(output_path))

        return with_cpu_threads(apply_hardware_encode(cmd))

    def _append_encoder_args(
        self,
        cmd: list[str],
        hw_caps: HWAccelCapabilities | None,
        codec: str,
        config: Config,
    ) -> None:
        """Mutates cmd in place."""
        if hw_caps and hw_caps.has_encoding:
            encoder, encoder_args = get_ffmpeg_encoder(
                hw_caps,
                codec=codec,
                preset=config.hardware.encoder_preset,
            )
            cmd.extend(["-c:v", encoder])
            cmd.extend(encoder_args)
            self._append_quality_args(cmd, encoder, _INTERMEDIATE_CRF)
            logger.info(f"Using hardware encoder: {encoder}")
        else:
            cmd.extend(["-c:v", "libx264"])
            cmd.extend(["-preset", "medium"])
            cmd.extend(["-crf", str(_INTERMEDIATE_CRF)])
            logger.info("Using software encoder: libx264")

    @staticmethod
    def _append_quality_args(cmd: list[str], encoder: str, crf: int) -> None:
        """Rate control varies by encoder (nvenc uses -cq, vaapi uses -global_quality, etc.)."""
        if "nvenc" in encoder:
            cmd.extend(["-cq", str(crf)])
        elif "videotoolbox" in encoder:
            # VideoToolbox uses -q:v for quality (already set in encoder_args)
            pass
        elif "vaapi" in encoder or "qsv" in encoder:
            cmd.extend(["-global_quality", str(crf)])
        else:
            cmd.extend(["-crf", str(crf)])

    def _parse_progress_line(
        self,
        line: str,
        duration: float,
        progress_callback: Callable[[float], None],
    ) -> None:
        if not line.startswith("out_time_ms="):
            return
        with contextlib.suppress(ValueError, IndexError):
            time_ms = int(line.split("=")[1])
            progress = min(time_ms / (duration * 1_000_000), 1.0)
            progress_callback(progress)

    def _handle_encode_failure(
        self,
        stderr: str,
        segment: ClipSegment,
        output_path: Path,
        progress_callback: Callable[[float], None],
        hw_caps: HWAccelCapabilities | None,
    ) -> None:
        if hw_caps and hw_caps.has_encoding:
            logger.warning(
                "Hardware encoding failed (%s); falling back to software",
                stderr.strip()[-200:],
            )
            note_fallback("clip re-encoded in software: the hardware encoder failed")
            self._extract_with_reencode(segment, output_path, progress_callback, use_hw_accel=False)
            return
        raise RuntimeError(f"Failed to extract clip: {ffmpeg_error_excerpt(stderr)}")

    def _run_with_progress(
        self,
        cmd: list[str],
        segment: ClipSegment,
        progress_callback: Callable[[float], None],
        hw_caps: HWAccelCapabilities | None,
        output_path: Path,
    ) -> None:
        """Run FFmpeg with progress monitoring.

        Args:
            cmd: FFmpeg command to run.
            segment: Clip segment being extracted.
            progress_callback: Callback for progress updates.
            hw_caps: Hardware capabilities (for fallback decision).
            output_path: Output path (for fallback re-encoding).
        """
        cmd.insert(1, "-progress")
        cmd.insert(2, "pipe:1")

        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        ) as process:
            while process.stdout is not None:
                line = process.stdout.readline()
                if not line and process.poll() is not None:
                    break
                self._parse_progress_line(line, segment.duration, progress_callback)

            if process.returncode != 0:
                stderr = process.stderr.read() if process.stderr else ""
                self._handle_encode_failure(
                    stderr, segment, output_path, progress_callback, hw_caps
                )

    def _extract_with_reencode(
        self,
        segment: ClipSegment,
        output_path: Path,
        progress_callback: Callable[[float], None] | None = None,
        use_hw_accel: bool = True,
        lossless: bool = False,
    ) -> None:
        """Extract clip with re-encoding (slower but ensures compatibility).

        Uses hardware acceleration (NVENC, VideoToolbox, etc.) when available.

        Args:
            segment: Clip segment to extract.
            output_path: Path for output file.
            progress_callback: Optional progress callback.
            use_hw_accel: Whether to use hardware acceleration if available.
            lossless: Encode losslessly in software, for a cut the film encodes again.
        """
        config = self._config
        hw_caps = (
            _get_hw_caps() if use_hw_accel and not lossless and config.hardware.enabled else None
        )

        cmd = self._build_reencode_command(segment, output_path, hw_caps, lossless)

        logger.debug(f"Running: {' '.join(cmd)}")

        if progress_callback:
            self._run_with_progress(cmd, segment, progress_callback, hw_caps, output_path)
        else:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if result.returncode != 0:
                # If hardware encoding failed, retry with software
                if hw_caps and hw_caps.has_encoding:
                    logger.warning("Hardware encoding failed, falling back to software")
                    note_fallback("clip re-encoded in software: the hardware encoder failed")
                    return self._extract_with_reencode(
                        segment, output_path, progress_callback, use_hw_accel=False
                    )
                raise RuntimeError(f"Failed to extract clip: {ffmpeg_error_excerpt(result.stderr)}")


def extract_clip(
    source_path: Path,
    start_time: float,
    end_time: float,
    output_path: Path | None = None,
    reencode: bool = False,
    buffer_start: bool = False,
    buffer_end: bool = False,
    buffer_seconds: float = TRANSITION_BUFFER,
    *,
    config: Config,
    scratch_dir: Path | None = None,
    lossless: bool = False,
) -> Path:
    """Convenience function to extract a single clip.

    Args:
        source_path: Path to source video.
        start_time: Start time in seconds.
        end_time: End time in seconds.
        output_path: Optional output path.
        reencode: Whether to re-encode.
        buffer_start: If True, add buffer at start for incoming crossfade.
        buffer_end: If True, add buffer at end for outgoing crossfade.
        buffer_seconds: Amount of buffer to add (default 0.5s).
        config: Application configuration.
        scratch_dir: The run's own scratch directory; the shared one when None.
        lossless: Re-encode losslessly, for a cut the film encodes again.

    Returns:
        Path to extracted clip.
    """
    reencode = _resolve_reencode(Path(source_path), reencode)
    actual_start, actual_end = _resolve_buffer_times(
        source_path, start_time, end_time, buffer_start, buffer_end, buffer_seconds
    )

    if output_path is None:
        output_path = _build_clip_output_path(
            source_path,
            actual_start,
            actual_end,
            buffer_start,
            buffer_end,
            reencode,
            scratch_dir=scratch_dir,
        )

    segment = ClipSegment(
        source_path=Path(source_path),
        start_time=actual_start,
        end_time=actual_end,
        asset_id="temp",
    )

    extractor = ClipExtractor(output_path.parent, config=config)
    segment.output_path = output_path

    if output_path.exists():
        logger.debug(f"Clip already exists: {output_path}")
        return output_path

    if reencode:
        _publish_whole(
            output_path,
            lambda path: extractor._extract_with_reencode(segment, path, lossless=lossless),
        )
    else:
        _publish_whole(output_path, lambda path: extractor._extract_copy(segment, path))

    return output_path


def _resolve_buffer_times(
    source_path: Path,
    start_time: float,
    end_time: float,
    buffer_start: bool,
    buffer_end: bool,
    buffer_seconds: float,
) -> tuple[float, float]:
    actual_start = start_time
    actual_end = end_time

    if buffer_start or buffer_end:
        video_duration = get_video_duration(source_path)
        if buffer_start:
            actual_start = max(0, start_time - buffer_seconds)
        if buffer_end:
            actual_end = (
                min(video_duration, end_time + buffer_seconds)
                if video_duration > 0
                else end_time + buffer_seconds
            )

    return actual_start, actual_end


def _clip_suffix(source_path: Path, reencode: bool) -> str:
    # A MOV may carry ProRes and PCM streams that cannot be copied into MP4.
    return ".mov" if not reencode and source_path.suffix.lower() == ".mov" else ".mp4"


# FFmpeg's QuickTime muxer takes these only in MP4 mode ("vp9 only supported in MP4."),
# so copying such a stream into a .mov clip fails before the first packet is written.
# Android phones and some editors do put VP9 and AV1 in a .MOV.
_QUICKTIME_UNCOPYABLE_CODECS = frozenset({"vp9", "av1"})


def _resolve_reencode(source_path: Path, reencode: bool) -> bool:
    """Whether this cut must go through the encoder rather than a stream copy.

    A copy the chosen container cannot mux is not a cheaper route, it is a dead
    one, so the clip is re-encoded with its selected timing instead.
    """
    if reencode or _clip_suffix(source_path, reencode=False) != ".mov":
        return reencode
    codec = get_video_codec(source_path)
    if codec not in _QUICKTIME_UNCOPYABLE_CODECS:
        return False
    logger.info(
        "%s carries %s, which QuickTime cannot hold: re-encoding this clip instead of copying it",
        source_path.name,
        codec,
    )
    return True


def _build_clip_output_path(
    source_path: Path,
    actual_start: float,
    actual_end: float,
    buffer_start: bool,
    buffer_end: bool,
    reencode: bool,
    *,
    scratch_dir: Path | None = None,
) -> Path:
    # WHY (#2452): the name is the same for every run cutting this window of this
    # file, so runs at once must each cut into a directory of their own.
    output_dir = scratch_dir if scratch_dir is not None else private_temp_dir("clips")
    source_hash = hashlib.sha256(str(source_path).encode()).hexdigest()[:8]
    buffer_suffix = (
        f"_b{int(buffer_start)}{int(buffer_end)}" if (buffer_start or buffer_end) else ""
    )
    enc_suffix = "_enc" if reencode else ""
    suffix = _clip_suffix(source_path, reencode)
    return (
        output_dir
        / f"clip_{source_hash}_{actual_start:.1f}_{actual_end:.1f}{buffer_suffix}{enc_suffix}{suffix}"
    )
