"""Streaming video assembler — constant-memory frame blending."""

from __future__ import annotations

import contextlib
import logging
import shutil
import subprocess
import threading
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from immich_memories.processing.clip_caption import (
    ClipCaption,
    caption_frame_windows,
    timeline_captions,
)
from immich_memories.processing.clip_encoder import encoder_args_for_plan
from immich_memories.processing.drawn_joins import PlayedJoin, played_join
from immich_memories.processing.encoding_plan import (
    EncodingPlan,
    HdrTransfer,
    OutputCodec,
    hdr_pipe_format,
    software_fallback_plan,
    uses_hardware_encoder,
)
from immich_memories.processing.ffmpeg_runner import drain_stderr_tail
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.join_canvas import JOIN_RATE, Canvas
from immich_memories.processing.join_policy import CUT, DIP, edge_frames, overlap_frames
from immich_memories.processing.join_spares import Spare, joins_on_cuts, spare_frames
from immich_memories.processing.memory_budget import assembly_frame_read_ahead
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.render_control import (
    adopt_child,
    check_render_stopped,
    release_child,
)
from immich_memories.processing.streaming_audio import (
    extract_and_mix_audio,
    mux_video_audio,
    probe_duration,
)
from immich_memories.processing.streaming_frame_blender import FrameBlender
from immich_memories.processing.streaming_frame_decoder import (
    ClipGaveNoFrames,
    HardwareDecodeFailed,
    make_decoder,
)
from immich_memories.progress_text import Stage, coded

if TYPE_CHECKING:
    from datetime import datetime

logger = logging.getLogger(__name__)


def _default_streaming_plan() -> EncodingPlan:
    """Concrete SDR/H.264 contract for standalone streaming callers."""
    return EncodingPlan(
        codec=OutputCodec.H264,
        encoder="libx264",
        encoder_args=("-preset", "medium", "-crf", "18"),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=False,
        pixel_format="yuv420p",
        container="mp4",
        crf=18,
    )


class StreamingEncoderWriteError(RuntimeError):
    """FFmpeg stopped accepting raw frames from the streaming encoder."""


def _notify_effective_plan(
    callback: Callable[[EncodingPlan], None] | None,
    plan: EncodingPlan,
) -> None:
    """Report the plan that actually encoded the artifact when requested."""
    if callback is not None:
        callback(plan)


def _notify_assembly_stage(
    callback: Callable[[float, str], None] | None, fraction: float, message: str
) -> None:
    if callback:
        callback(fraction, message)


class StreamingEncoder:
    """Encode raw frames to video via FFmpeg stdin pipe."""

    def __init__(
        self,
        output_path: Path,
        width: int,
        height: int,
        fps: int,
        encoding_plan: EncodingPlan | None = None,
        ffmpeg_command: Sequence[str] = ("ffmpeg",),
    ) -> None:
        self._output_path = output_path
        self._width = width
        self._height = height
        self._fps = fps
        self._encoding_plan = encoding_plan or _default_streaming_plan()
        self._encoder_args = encoder_args_for_plan(self._encoding_plan, frame_size=(width, height))
        self._target_transfer = self._encoding_plan.target_transfer
        self._ffmpeg_command = tuple(ffmpeg_command)
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_tail = bytearray()
        self._stderr_reader: threading.Thread | None = None

    def start(self) -> None:
        """Start the FFmpeg encode process."""
        # WHY: For HDR, data arrives as yuv420p10le (native format, zero conversion).
        # The rawvideo pipe STRIPS color range metadata — without explicit flags,
        # the encoder assumes full range (0-1023) when data is tv range (64-940)
        # = washed out colors. Must tag input with color metadata.
        target_type = (
            self._target_transfer.value if self._target_transfer is not HdrTransfer.NONE else "sdr"
        )
        vf_args = ["-vf", get_colorspace_filter(target_type).removeprefix(",")]
        input_color_args: list[str] = []
        if self._target_transfer is HdrTransfer.HLG:
            input_color_args = [
                "-color_range",
                "tv",
                "-color_trc",
                "arib-std-b67",
                "-color_primaries",
                "bt2020",
                "-colorspace",
                "bt2020nc",
            ]
        elif self._target_transfer is HdrTransfer.PQ:
            input_color_args = [
                "-color_range",
                "tv",
                "-color_trc",
                "smpte2084",
                "-color_primaries",
                "bt2020",
                "-colorspace",
                "bt2020nc",
            ]

        # WHY: frames arrive in the layout the encoder reads, so it converts
        # nothing: P010 or yuv420p10le for HDR, 8-bit yuv420p for SDR.
        input_pix_fmt = (
            hdr_pipe_format(self._encoding_plan) if self._encoding_plan.hdr else "yuv420p"
        )

        cmd = [
            *self._ffmpeg_command,
            "-y",
            "-nostats",
            "-f",
            "rawvideo",
            "-pix_fmt",
            input_pix_fmt,
            "-s",
            f"{self._width}x{self._height}",
            "-r",
            str(self._fps),
            *input_color_args,
            "-i",
            "pipe:0",
            *vf_args,
            *self._encoder_args,
            "-movflags",
            "+faststart",
            str(self._output_path),
        ]
        cmd = with_cpu_threads(
            apply_hardware_encode(cmd, pixel_format=self._encoding_plan.pixel_format),
            program_tokens=len(self._ffmpeg_command),
        )
        self._proc = subprocess.Popen(  # noqa: S603, S607
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        adopt_child(self._proc)
        # WHY: FFmpeg <= 6.1 prints stats/warnings from the transcode thread and
        # stops reading stdin once the 64 KB stderr pipe is full — draining
        # only in finish() deadlocks any encode longer than a few minutes.
        self._stderr_tail = bytearray()
        self._stderr_reader = threading.Thread(
            target=drain_stderr_tail,
            args=(self._proc.stderr, self._stderr_tail),
            name="streaming-encoder-stderr",
            daemon=True,
        )
        self._stderr_reader.start()

    def write_frame(self, frame: np.ndarray) -> None:
        """Write one frame to the encoder. Uses memoryview for zero-copy."""
        assert self._proc is not None and self._proc.stdin is not None  # noqa: S101
        check_render_stopped()
        # WHY: ndarray.data is a memoryview — avoids copying ~25 MB per 4K frame
        # that .tobytes() would allocate
        try:
            self._proc.stdin.write(frame.data)
        except BrokenPipeError as exc:
            raise StreamingEncoderWriteError("Streaming encoder stopped accepting frames") from exc

    def finish(self) -> None:
        """Close stdin pipe and wait for FFmpeg to finish."""
        if self._proc is None:
            return
        assert self._proc.stdin is not None  # noqa: S101
        with contextlib.suppress(BrokenPipeError):
            self._proc.stdin.close()
        self._proc.wait(timeout=3600)
        release_child(self._proc)
        if self._stderr_reader is not None:
            self._stderr_reader.join(timeout=30)
        if self._proc.returncode != 0:
            stderr = bytes(self._stderr_tail).decode(errors="replace")
            raise RuntimeError(
                f"Streaming encode failed (exit {self._proc.returncode}): {stderr[-500:]}"
            )


def _how_it_ended(encoder: StreamingEncoder) -> str:
    """FFmpeg's own words, or its exit, once it has stopped taking frames."""
    try:
        encoder.finish()
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as ended:
        return str(ended)
    return "FFmpeg ended without an error"


def _sequence_frame_counts(
    clips: list, transitions: list[str], fps: int, fade_duration: float, fade_frames: int | None
) -> tuple[int, int]:
    """Validate the sequence and return its fade and total frame counts."""
    if len(transitions) != len(clips) - 1:
        raise ValueError(f"Expected {len(clips) - 1} transitions, got {len(transitions)}")

    if fade_frames is None:
        fade_frames = int(fade_duration * fps)
    total = sum(int(c.duration * fps) for c in clips)
    overlap = sum(overlap_frames(kind, fade_frames) for kind in transitions)
    return fade_frames, max(1, total - overlap)


def assemble_with_software_decode_fallback(
    clips: list,
    transitions: list[str],
    output_path: Path,
    width: int,
    height: int,
    fps: int,
    fade_duration: float = 0.5,
    encoding_plan: EncodingPlan | None = None,
    ctx: Any | None = None,
    privacy_mode: bool = False,
    date_overlay: bool = False,
    place_overlay: bool = False,
    caption_locale: str = "en",
    scale_mode: str = "blur",
    progress_callback: Callable[[int, int], None] | None = None,
    frame_preview_callback: Callable[[bytes], None] | None = None,
    audio_work_dir: Path | None = None,
    effective_plan_callback: Callable[[EncodingPlan], None] | None = None,
    _allow_runtime_fallback: bool = True,
    probe_cache: ProbeCache | None = None,
    *,
    fade_frames: int | None = None,
    dip_color: str = "white",
    straight_fades: frozenset[int] = frozenset(),
) -> list[Path]:
    """``assemble_streaming``, run again in software when a clip's hardware decode fails."""
    arguments = locals().copy()
    try:
        return assemble_streaming(**arguments)
    except HardwareDecodeFailed:
        if ctx is None or getattr(ctx, "decode_capabilities", None) is None:
            raise
        logger.warning("Hardware decoding failed; retrying the streaming assembly in software")
        _clear_clip_audio(audio_work_dir)
        return assemble_streaming(**(arguments | {"ctx": replace(ctx, decode_capabilities=None)}))


def assemble_streaming(
    clips: list,
    transitions: list[str],
    output_path: Path,
    width: int,
    height: int,
    fps: int,
    fade_duration: float = 0.5,
    encoding_plan: EncodingPlan | None = None,
    ctx: Any | None = None,
    privacy_mode: bool = False,
    date_overlay: bool = False,
    place_overlay: bool = False,
    caption_locale: str = "en",
    scale_mode: str = "blur",
    progress_callback: Callable[[int, int], None] | None = None,
    frame_preview_callback: Callable[[bytes], None] | None = None,
    audio_work_dir: Path | None = None,
    effective_plan_callback: Callable[[EncodingPlan], None] | None = None,
    _allow_runtime_fallback: bool = True,
    probe_cache: ProbeCache | None = None,
    *,
    fade_frames: int | None = None,
    dip_color: str = "white",
    straight_fades: frozenset[int] = frozenset(),
) -> list[Path]:
    """Assemble clips via streaming frame blending (constant memory).

    Returns list of per-clip audio WAV paths extracted during decoding.
    A supplied fade_frames keeps the full assembler's shared audio/video overlap.
    """
    fade_frames, total_frames = _sequence_frame_counts(
        clips, transitions, fps, fade_duration, fade_frames
    )
    probe_cache = probe_cache or ProbeCache()

    captions, caption_font = timeline_captions(clips, date_overlay, place_overlay, caption_locale)
    plan = encoding_plan or _default_streaming_plan()
    hdr_type = plan.target_transfer.value if plan.hdr else None
    encoder = StreamingEncoder(output_path, width, height, fps, encoding_plan=plan)
    blender = FrameBlender(
        sink=encoder,
        width=width,
        height=height,
        is_hdr=hdr_type is not None,
        planar_sdr=hdr_type is None,
        semi_planar=hdr_type is not None and hdr_pipe_format(plan) == "p010le",
        total_frames=total_frames,
        # WHY: Throttle callbacks to every ~0.5s worth of frames to avoid UI overhead
        report_interval=max(1, fps // 2),
        progress_callback=progress_callback,
        frame_preview_callback=frame_preview_callback,
        dip_color=dip_color,
        transfer=hdr_type,
    )

    def retry_in_software() -> list[Path] | None:
        if not _allow_runtime_fallback or not uses_hardware_encoder(plan):
            return None
        fallback_plan = software_fallback_plan(plan)
        logger.warning(
            "Hardware encoder %s failed; retrying %s streaming assembly in software",
            plan.encoder,
            fallback_plan.codec.value,
        )
        _clear_clip_audio(audio_work_dir)
        return assemble_streaming(
            clips,
            transitions,
            output_path,
            width,
            height,
            fps,
            fade_duration,
            fallback_plan,
            ctx,
            privacy_mode,
            date_overlay,
            place_overlay,
            caption_locale,
            scale_mode,
            progress_callback,
            frame_preview_callback,
            audio_work_dir,
            effective_plan_callback,
            _allow_runtime_fallback=False,
            probe_cache=probe_cache,
            fade_frames=fade_frames,
            dip_color=dip_color,
            straight_fades=straight_fades,
        )

    try:
        encoder.start()
    except (OSError, subprocess.TimeoutExpired):
        fallback_result = retry_in_software()
        if fallback_result is not None:
            return fallback_result
        raise

    try:
        _encode_clip_sequence(
            clips,
            transitions,
            blender,
            fade_frames,
            width,
            height,
            fps,
            ctx,
            privacy_mode,
            captions,
            caption_font,
            scale_mode,
            hdr_type,
            audio_work_dir=audio_work_dir,
            probe_cache=probe_cache,
            encoder_name=plan.encoder,
            pipe_format=hdr_pipe_format(plan),
            straight_fades=straight_fades,
        )
    except StreamingEncoderWriteError as stopped:
        ended = _how_it_ended(encoder)
        fallback_result = retry_in_software()
        if fallback_result is not None:
            return fallback_result
        raise StreamingEncoderWriteError(f"{stopped}: {ended}") from stopped
    except Exception:  # WHY: cleanup safety net — ensures encoder.finish() on non-encoder errors
        with contextlib.suppress(OSError, subprocess.TimeoutExpired, RuntimeError):
            encoder.finish()
        raise

    try:
        encoder.finish()
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        fallback_result = retry_in_software()
        if fallback_result is not None:
            return fallback_result
        raise

    if progress_callback:
        progress_callback(total_frames, total_frames)
    _notify_effective_plan(effective_plan_callback, plan)
    logger.info(f"Streaming assembly complete: {len(clips)} clips → {output_path.name}")

    # Collect audio WAV files extracted by FrameDecoder during the encode pass
    audio_paths: list[Path] = []
    if audio_work_dir:
        for clip_idx in range(len(clips)):
            wav = audio_work_dir / f"clip_{clip_idx}_audio.wav"
            if wav.exists():
                audio_paths.append(wav)
            else:
                audio_paths.append(Path())
    return audio_paths


def _clear_clip_audio(audio_work_dir: Path | None) -> None:
    """Remove a failed attempt's clip WAVs, which may be cut short, before a retry (#2345)."""
    if audio_work_dir is not None:
        for stale in audio_work_dir.glob("clip_*_audio.wav"):
            stale.unlink(missing_ok=True)


def _starting_with(
    first: np.ndarray, rest: Generator[np.ndarray, None, str | None]
) -> Generator[np.ndarray, None, str | None]:
    """``first``, then the rest of the clip, ending with what its decoder said."""
    yield first
    return (yield from rest)


def _seen(transitions: list[str], played: Sequence[PlayedJoin | None]) -> list[str]:
    """How the pictures meet at each place: a drawn join always stands on a cut."""
    return [kind if join is None else CUT for kind, join in zip(transitions, played, strict=True)]


def _clip_edges(transitions: list[str], index: int, fade_frames: int) -> tuple[int, int, int]:
    """Frames clip `index` dips in on, dips out on, and shares with the next clip."""
    incoming = transitions[index - 1] if index > 0 else CUT
    outgoing = transitions[index] if index < len(transitions) else CUT
    return (
        edge_frames(DIP, fade_frames) if incoming == DIP else 0,
        edge_frames(DIP, fade_frames) if outgoing == DIP else 0,
        overlap_frames(outgoing, fade_frames),
    )


# Frames of the joins' rate a caption takes to go before a drawn join, and to come back after it.
_CAPTION_FADE = 8


@dataclass(frozen=True, slots=True)
class _FilmJoins:
    """The film's drawn joins, and what each clip shows and says around its own."""

    played: list[PlayedJoin | None]
    # Per clip: the pictures it needs past its own, when its caption shows, and how it fades.
    spares: list[Spare]
    windows: list[tuple[int, int] | None]
    fades: list[tuple[int, int]]

    @classmethod
    def of(
        cls, clips: list, transitions: list[str], fade_frames: int, canvas: Canvas, fps: int
    ) -> _FilmJoins:
        played = [
            None if join is None else played_join(join, canvas)
            for join in joins_on_cuts(clips, transitions, fps, fade_frames)
        ]
        # A join drawn over a dip leaves the pictures and the words none of it.
        transitions = _seen(transitions, played)
        around = [(0, 0) if join is None else (join.before, join.after) for join in played]
        under = list(zip([0, *(b for _, b in around)], [*(a for a, _ in around), 0], strict=True))
        fade = round(_CAPTION_FADE * fps / JOIN_RATE)
        return cls(
            played,
            spare_frames(around),
            caption_frame_windows(clips, transitions, fps, fade_frames, under),
            [(fade if opening else 0, fade if closing else 0) for opening, closing in under],
        )

    def after(self, clip_idx: int) -> PlayedJoin | None:
        return self.played[clip_idx] if clip_idx < len(self.played) else None

    def held_back(self, clip_idx: int, overlap: int) -> int:
        """The clip's last own frames, which play under what follows it and not before."""
        join = self.after(clip_idx)
        return overlap if join is None else join.before

    def around_clip(self, clip_idx: int) -> dict[str, Any]:
        """What the clip's decoder has to know. Its caption counts from the first picture the
        decoder gives, which is a spare one when a join opens the clip."""
        window, spare = self.windows[clip_idx], self.spares[clip_idx]
        return {
            "spare": spare,
            "caption_window": window and (window[0] + spare.before, window[1] + spare.before),
            "caption_fades": self.fades[clip_idx],
        }


def _emit_shared(
    blender: FrameBlender,
    active: Generator[np.ndarray, None, str | None],
    following: Generator[np.ndarray, None, str | None],
    join: PlayedJoin | None,
    overlap: int,
    straight: bool,
) -> int:
    """Write the frames two clips share; how many of the second one's own they were."""
    if join is None:
        blender.emit_crossfade(active, following, overlap, straight=straight)
        return overlap
    blender.emit_join(active, following, join)
    return join.after


def _encode_clip_sequence(
    clips: list,
    transitions: list[str],
    blender: FrameBlender,
    fade_frames: int,
    width: int,
    height: int,
    fps: int,
    ctx: Any | None,
    privacy_mode: bool,
    captions: list[ClipCaption] | None,
    caption_font: str | None,
    scale_mode: str,
    hdr_type: str | None,
    audio_work_dir: Path | None = None,
    probe_cache: ProbeCache | None = None,
    encoder_name: str = "",
    pipe_format: str = "yuv420p10le",
    straight_fades: frozenset[int] = frozenset(),
) -> int:
    """Encode all clips with transitions, tracking frame count for progress."""
    active_iter: Generator[np.ndarray, None, str | None] | None = None
    skip_frames = 0
    read_ahead = assembly_frame_read_ahead(width, height, encoder=encoder_name)

    clip_captions: list[ClipCaption | None] = (
        list(captions) if captions is not None else [None] * len(clips)
    )
    canvas = Canvas(width, height, fps, hdr_type is not None and pipe_format == "p010le", hdr_type)
    joins = _FilmJoins.of(clips, transitions, fade_frames, canvas, fps)
    seen = _seen(transitions, joins.played)

    def decoder_for(clip_idx: int) -> Generator[np.ndarray, None, str | None]:
        frames = make_decoder(
            clips[clip_idx],
            clip_idx,
            width,
            height,
            fps,
            ctx,
            privacy_mode,
            clip_captions[clip_idx],
            caption_font,
            scale_mode,
            hdr_type,
            audio_work_dir=audio_work_dir,
            **joins.around_clip(clip_idx),
            probe_cache=probe_cache,
            planar_sdr=True,
            hdr_pipe_format=pipe_format,
        ).iter_borrowed_frames(read_ahead=read_ahead)
        cleanup.callback(frames.close)
        # WHY (#2824): a clip that gives no frame at all leaves the film. Its first
        # frame is pulled here, before the blender would hold the frame before it
        # for the clip's whole length.
        try:
            first = next(frames)
        except StopIteration as end:
            raise ClipGaveNoFrames(clip_idx, end.value) from None
        return _starting_with(first, frames)

    # A retained failure traceback must not keep a decoder or its pipes alive.
    with contextlib.ExitStack() as cleanup:
        for clip_idx, clip in enumerate(clips):
            check_render_stopped()
            if active_iter is None:
                active_iter = decoder_for(clip_idx)

            name = f"clip {clip_idx} ({clip.path.name})"
            dip_in, dip_out, overlap = _clip_edges(seen, clip_idx, fade_frames)
            join = joins.after(clip_idx)
            shared = joins.held_back(clip_idx, overlap)
            body_frames = int(clip.duration * fps) - skip_frames - shared - dip_in - dip_out

            blender.emit_dip(active_iter, dip_in, rising=True, clip=name)
            blender.emit_body(active_iter, body_frames, clip=name)
            blender.emit_dip(active_iter, dip_out, rising=False, clip=name)

            following = None
            skip_frames = 0
            if (overlap or join) and clip_idx + 1 < len(clips):
                following = decoder_for(clip_idx + 1)
                skip_frames = _emit_shared(
                    blender, active_iter, following, join, overlap, clip_idx in straight_fades
                )
            active_iter.close()
            active_iter = following

    return blender.frames_written


def streaming_assemble_full(
    clips: list,
    transitions: list[str],
    output_path: Path,
    width: int,
    height: int,
    fps: int,
    fade_duration: float = 0.5,
    encoding_plan: EncodingPlan | None = None,
    ctx: Any | None = None,
    normalize_audio: bool = True,
    privacy_mode: bool = False,
    date_overlay: bool = False,
    place_overlay: bool = False,
    caption_locale: str = "en",
    scale_mode: str = "blur",
    progress_callback: Callable[[float, str], None] | None = None,
    frame_preview_callback: Callable[[bytes], None] | None = None,
    probe_cache: ProbeCache | None = None,
    effective_plan_callback: Callable[[EncodingPlan], None] | None = None,
    captured_at: datetime | None = None,
    dip_color: str = "white",
    straight_fades: frozenset[int] = frozenset(),
) -> Path:
    """Full streaming assembly: plan-bound video encode + audio mix + mux."""
    # Quantize once: a float round trip through seconds can lose another video frame.
    fade_frames = int(fade_duration * fps)
    probe_cache = probe_cache or ProbeCache()
    plan = encoding_plan or _default_streaming_plan()
    work_dir = output_path.parent / ".streaming_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    video_only = work_dir / f"video.{plan.container}"
    audio_only = work_dir / "audio.m4a"
    audio_work_dir = work_dir / "audio_clips"
    audio_work_dir.mkdir(exist_ok=True)

    try:
        _notify_assembly_stage(progress_callback, 0.07, coded(Stage.RENDER_ASSEMBLY))

        # WHY: Scale frame-level progress into [0.07, 0.85) range so the caller
        # sees continuous updates during the heavy encode phase.
        def _frame_progress(frames_done: int, frames_total: int) -> None:
            if progress_callback and frames_total > 0:
                frac = frames_done / frames_total
                scaled = 0.07 + frac * 0.80
                total_secs = frames_total / fps if fps > 0 else 0
                done_secs = frames_done / fps if fps > 0 else 0
                time_done = f"{int(done_secs // 60)}:{int(done_secs % 60):02d}"
                time_total = f"{int(total_secs // 60)}:{int(total_secs % 60):02d}"
                progress_callback(
                    scaled,
                    coded(
                        Stage.RENDER_ENCODING_CLOCK,
                        done=time_done,
                        total=time_total,
                        percent=f"{frac * 100:.0f}",
                    ),
                )

        # WHY: Extract audio in the same FFmpeg pass as video decoding.
        # This eliminates the separate audio extraction pass and ensures
        # audio timing matches decoded video frames exactly.
        clip_audio_paths = assemble_with_software_decode_fallback(
            clips=clips,
            transitions=transitions,
            output_path=video_only,
            width=width,
            height=height,
            fps=fps,
            fade_duration=fade_duration,
            fade_frames=fade_frames,
            dip_color=dip_color,
            straight_fades=straight_fades,
            encoding_plan=plan,
            ctx=ctx,
            privacy_mode=privacy_mode,
            date_overlay=date_overlay,
            place_overlay=place_overlay,
            caption_locale=caption_locale,
            scale_mode=scale_mode,
            progress_callback=_frame_progress,
            frame_preview_callback=frame_preview_callback,
            audio_work_dir=audio_work_dir,
            effective_plan_callback=effective_plan_callback,
            probe_cache=probe_cache,
        )

        _notify_assembly_stage(progress_callback, 0.85, coded(Stage.RENDER_AUDIO_MIX))

        # WHY: Probe actual video duration so the audio filter graph can
        # clamp its output to match. This avoids re-encoding audio in the
        # mux step (which would cause double-AAC priming delay).
        video_dur = probe_duration(video_only, probe_cache=probe_cache)

        extract_and_mix_audio(
            clips=clips,
            transitions=transitions,
            output_path=audio_only,
            fade_duration=fade_duration,
            fade_frames=fade_frames,
            fps=fps,
            normalize_audio=normalize_audio,
            privacy_mode=privacy_mode,
            pre_extracted_audio=clip_audio_paths,
            video_duration=video_dur,
            probe_cache=probe_cache,
        )

        _notify_assembly_stage(progress_callback, 0.95, coded(Stage.RENDER_MUX))

        mux_video_audio(video_only, audio_only, output_path, captured_at)

        logger.info(f"Full streaming assembly complete: {len(clips)} clips → {output_path.name}")
        return output_path
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
