"""Content-backed background generation for title screens.

Streams slow-motion video backgrounds from a source clip.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.ending_timing import smooth
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.ffmpeg_runner import stop_owned_process
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.titles.motion_interpolation import FlowInterpolator, build_flow_interpolator

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# WHY (#517): Catmull-Rom only needs two frames, so `is_active` accepted two — but
# two frames stretched across the 3.5s ease is a still image with a smear on it.
# The default request is 0.5s of source, ~15 frames at 30fps; five is where the
# ease still has distinct motion to interpolate. Below that the static background
# is the better picture. No realistic clip falls short: five frames at 30fps is
# 0.17s, and the window itself is already floored at 0.1s.
_MIN_SOURCE_FRAMES = 5

#: Seconds over which an opening title deblurs into its first clip: the frames
#: whose in-betweens are motion-interpolated rather than the nearest source.
REVEAL_SECONDS = 1.0

# Half a second of source at native fps; a decode still running long after that
# is wedged rather than slow, and the static background is the better picture.
_SOURCE_DECODE_TIMEOUT_SECONDS = 30


def opening_blur(progress: float, duration: float) -> float:
    """The opening comes into focus in its last second, on either renderer."""
    return smooth((1.0 - progress) * duration / REVEAL_SECONDS)


class SlowmoBackgroundReader:
    """Generates smooth slow-motion frames without changing their transfer.

    Pre-reads all source frames (typically 15 at 0.5s/30fps), then
    motion-interpolates the frames in between on demand (motion_interpolation).

    HDR content remains in its source transfer. The title encoder receives
    that transfer explicitly so content-backed title frames can be tagged and
    encoded without a destructive HDR-to-SDR-to-HDR round trip.
    """

    def __init__(
        self,
        clip_path: Path,
        width: int,
        height: int,
        fps: float,
        title_duration: float = 3.5,
        source_transfer: HdrTransfer = HdrTransfer.NONE,
    ):
        """The whole source plays in slow motion that reaches the clip's own speed on the
        last frame, the one before the clip resumes, with motion-interpolated in-between
        frames over the deblur. When those can't be had, it plays frame for frame at its
        own speed instead.
        """
        self._source_frames: list[np.ndarray] = []
        self._float_cache: dict[int, np.ndarray] = {}
        self._output_index = 0
        self._duration = title_duration
        self._transfer = source_transfer
        self._total_output_frames = int(title_duration * fps)
        self._reveal_frames = round(REVEAL_SECONDS * fps)
        self._interpolator: FlowInterpolator | None = None

        if not shutil.which("ffmpeg"):
            return

        from immich_memories.processing.clip_probing import probe_format_duration

        clip_duration = probe_format_duration(clip_path) or 3.0
        if clip_duration < 0.1:
            return

        source_is_hdr = source_transfer is not HdrTransfer.NONE

        # WHY: extract source frames at native fps — no slowdown in FFmpeg.
        # Interpolation happens in Python for smooth blending.
        # The whole file: its pre-render is exactly the seconds the title borrows, and
        # the clip resumes after its last frame.
        cmd = with_cpu_threads([
            "ffmpeg",
            "-ss", "0",
            "-i", str(clip_path),
            "-f", "rawvideo",
            "-pix_fmt", "rgb48le" if source_is_hdr else "rgb24",
            "-an",
            "pipe:1",
        ])  # fmt: skip

        returncode = self._decode_source_frames(
            cmd, (height, width, 3), np.uint16 if source_is_hdr else np.uint8
        )
        if returncode is None:
            logger.debug(f"No source frames read from {clip_path.name}")
            self._source_frames.clear()
            return

        # WHY (#517): frames are appended as they stream, so a decode that dies
        # partway still leaves a handful behind. Keeping them let the 3.5s ease
        # animate a ~0.1s sliver of source — a nearly frozen, smearing title
        # background. A run that failed, or that never produced enough frames for
        # the ease to read as motion, has nothing worth animating: drop the lot so
        # the caller's static-frame fallback engages.
        if returncode != 0 or len(self._source_frames) < _MIN_SOURCE_FRAMES:
            logger.warning(
                f"Slowmo decode of {clip_path.name} exited {returncode} with "
                f"{len(self._source_frames)} frames; falling back to a static background"
            )
            self._source_frames.clear()
            return

        logger.info(
            f"Loaded {len(self._source_frames)} source frames for "
            f"{self._total_output_frames} output frames ({title_duration}s)"
        )
        self._interpolator = build_flow_interpolator(
            self._source_frames, warps_needed=self._reveal_frames
        )

    def _decode_source_frames(
        self,
        cmd: list[str],
        shape: tuple[int, int, int],
        dtype: type[np.uint8] | type[np.uint16],
    ) -> int | None:
        """Stream FFmpeg's raw frames into the source list; None if the decode broke.

        WHY streaming + native dtype (#408): capture_output=True held every raw
        frame (746 MB for 15 frames at 4K 16-bit) while float32 copies (1.5 GB)
        accumulated beside it — a 2.2 GB peak. Reading the pipe one frame at a
        time and keeping frames in their native dtype caps the working set at the
        raw frames plus the small float window read_frame converts on demand.
        """
        frame_size = int(np.prod(shape)) * np.dtype(dtype).itemsize
        proc: subprocess.Popen[bytes] | None = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(frame_size)
                if len(chunk) < frame_size:
                    break
                self._source_frames.append(np.frombuffer(chunk, dtype=dtype).reshape(shape))
            return proc.wait(timeout=_SOURCE_DECODE_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError) as e:
            logger.debug(f"Slowmo source decode failed: {e}")
            return None
        finally:
            if proc is not None:
                stop_owned_process(proc)

    @property
    def is_active(self) -> bool:
        return len(self._source_frames) >= 2

    def backdrop(self) -> Iterator[np.ndarray]:
        """The CPU opening, in film colours. Start again if the encoder retries in software."""
        import cv2

        from .behind_text import still_behind_text
        from .ending_service import BLUR_DOWNSCALE, blur_sigma

        self._output_index = 0
        transfer = self._transfer.value if self._transfer is not HdrTransfer.NONE else None
        held = None
        for n in range(self._total_output_frames):
            frame = self.read_frame()
            if frame is None:
                return
            # The first frame holds under the blur. Enlarge and shade it only once.
            if frame is not held:
                height, width = frame.shape[:2]
                size = max(2, width // BLUR_DOWNSCALE), max(2, height // BLUR_DOWNSCALE)
                small = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
                soft = cv2.GaussianBlur(small, (0, 0), blur_sigma(height))
                shaded = still_behind_text(soft, *size, transfer)
                blurred = cv2.resize(shaded, (width, height), interpolation=cv2.INTER_LINEAR)
                held = frame
            share = opening_blur(n / self._total_output_frames, self._duration)
            yield blurred if share == 1 else cv2.addWeighted(blurred, share, frame, 1 - share, 0)

    def read_frame(self) -> np.ndarray | None:
        """Generate the next interpolated frame.

        Maps output frame index to a fractional position in the source
        frames, then linearly blends the two adjacent source frames.
        """
        if not self.is_active:
            return None
        if self._output_index >= self._total_output_frames:
            return None
        if self._interpolator is not None:
            return self._interpolated_frame(self._interpolator)

        indices, t = self._blend_window()
        if t in (0, 1):
            self._output_index += 1
            return self._as_float(indices[1 + int(t)])

        # WHY: Catmull-Rom cubic interpolation uses 4 frames instead of 2.
        # This eliminates the "pop" at frame pair boundaries that linear
        # interpolation creates (C1 continuity vs C0).
        p0 = self._as_float(indices[0])
        p1 = self._as_float(indices[1])
        p2 = self._as_float(indices[2])
        p3 = self._as_float(indices[3])

        frame = 0.5 * (
            2.0 * p1
            + (-p0 + p2) * t
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * (t * t)
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * (t * t * t)
        )
        np.clip(frame, 0.0, 1.0, out=frame)

        self._output_index += 1
        return frame

    def _blend_window(self) -> tuple[tuple[int, int, int, int], float]:
        """Which four source frames the next output frame blends, and by how much.

        Without interpolated in-betweens the source plays frame for frame into
        the cut (see _source_position).

        Shared by the numpy path and the GPU one so the two cannot drift.
        """
        n_src = len(self._source_frames)
        src_pos = self._source_position(n_src)
        idx = min(int(src_pos), n_src - 2)
        return (
            (max(0, idx - 1), idx, min(idx + 1, n_src - 1), min(idx + 2, n_src - 1)),
            src_pos - idx,
        )

    def _source_position(self, n_src: int) -> float:
        """Which source frame (fractional) the current output frame shows."""
        last = max(1, self._total_output_frames - 1)
        progress = self._output_index / last
        if self._interpolator is not None:
            # WHY this power: s = (n-1)·p^k reaches the last frame at the cut,
            # and k = last/(n-1) makes its slope there one source frame per
            # output frame, so the motion runs on into the clip at its own
            # speed. Below that it is near-frozen under the full blur.
            exponent = max(1.0, last / max(1, n_src - 1))
            return (n_src - 1) * progress**exponent
        # WHY frame for frame without interpolation (#2389): blending two source
        # frames is a double exposure, not a picture halfway between them. A pan
        # slowed to a third held for two frames and jumped on the third as the
        # blur lifted, then sped up at the cut. Played at its own speed it moves
        # on every frame and runs straight on into the clip; before that it
        # holds the first frame under the blur.
        frames_left = last - self._output_index
        return float(max(0, (n_src - 1) - frames_left))

    def _interpolated_frame(self, interpolator: FlowInterpolator) -> np.ndarray:
        """The next opening frame: warped in-between frames once the deblur starts."""
        position = self._source_position(len(self._source_frames))
        deblur_from = self._total_output_frames - self._reveal_frames
        self._output_index += 1
        if self._output_index > deblur_from:
            return interpolator.frame_at(position)
        # Under the full blur the nearest frame is indistinguishable and free.
        return self._as_float(round(position))

    @property
    def blends_on_device(self) -> bool:
        """Whether a GPU caller may blend the sources itself via next_blend.

        Not when the frames are motion-interpolated: that warp runs here.
        """
        return self._interpolator is None

    @property
    def source_frames(self) -> list[np.ndarray]:
        """The frames the whole animation interpolates between."""
        return self._source_frames

    def next_blend(self) -> tuple[tuple[int, int, int, int], float] | None:
        """Advance one output frame and report its blend, doing no pixel work.

        For callers that can interpolate on the device: the sources never
        change, so only four indices and a weight need to cross per frame.
        """
        if not self.is_active or self._output_index >= self._total_output_frames:
            return None
        window = self._blend_window()
        self._output_index += 1
        return window

    def _as_float(self, idx: int) -> np.ndarray:
        """Normalized float32 view of one source frame, cached for the 4-frame
        Catmull-Rom window. Access is monotonic, so each frame converts once
        and the float working set never exceeds four frames."""
        cached = self._float_cache.get(idx)
        if cached is not None:
            return cached
        raw = self._source_frames[idx]
        scale = 65535.0 if raw.dtype == np.uint16 else 255.0
        frame = raw.astype(np.float32) / scale
        self._float_cache[idx] = frame
        while len(self._float_cache) > 4:
            del self._float_cache[min(self._float_cache)]
        return frame

    def close(self) -> None:
        self._source_frames.clear()
        self._float_cache.clear()

    def __del__(self) -> None:
        self.close()
