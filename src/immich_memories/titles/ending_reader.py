"""The last clip's end, streamed to the GPU renderer at the pace of the ending."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import numpy as np

from immich_memories.ending_timing import source_seconds
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.ffmpeg_runner import stop_owned_process
from immich_memories.processing.ffmpeg_threads import with_cpu_threads

logger = logging.getLogger(__name__)


class EndingReader:
    """Streams the last clip's borrowed end to the GPU renderer, at the pace of the ending.

    Positions only move forward, so four decoded frames are ever held, whatever the
    film's size and frame rate. A decode that stops early holds its last frame.
    """

    #: The renderer uploads the frames this class returns; it holds no source list.
    blends_on_device = False

    def __init__(
        self,
        clip_path: Path,
        width: int,
        height: int,
        fps: float,
        duration: float,
        source_transfer: HdrTransfer = HdrTransfer.NONE,
    ) -> None:
        from immich_memories.processing.clip_probing import probe_format_duration

        self._shape = (height, width, 3)
        self._fps, self._duration = fps, duration
        self._borrowed = probe_format_duration(clip_path)
        self._output_index = 0
        self._window: dict[int, np.ndarray] = {}
        self._last = -1
        self._ended = False
        hdr = source_transfer is not HdrTransfer.NONE
        self._dtype: type[np.uint8] | type[np.uint16] = np.uint16 if hdr else np.uint8
        cmd = with_cpu_threads([
            "ffmpeg", "-v", "error", "-i", str(clip_path),
            "-f", "rawvideo", "-pix_fmt", "rgb48le" if hdr else "rgb24", "-an", "pipe:1",
        ])  # fmt: skip
        self._process: subprocess.Popen[bytes] | None = None
        try:
            self._process = subprocess.Popen(  # noqa: S603
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
        except OSError as exc:
            logger.warning("Could not read the last clip for the ending: %s", exc)
        self._decode_through(0)

    @property
    def is_active(self) -> bool:
        return self._last >= 0

    def read_frame(self) -> np.ndarray | None:
        """The next output frame as float32 RGB, or None when the clip gave no picture."""
        if not self.is_active:
            return None
        position = (
            source_seconds(self._output_index / self._fps, self._borrowed, self._duration)
            * self._fps
        )
        self._output_index += 1
        # A position a rounding error off a frame is that frame, not a blend of two.
        whole = int(position + 1e-6)
        share = max(0.0, position - whole)
        self._decode_through(whole + 1)
        here = self._held(whole)
        if share < 1e-3 or whole >= self._last:
            return here
        return here * (1 - share) + self._held(whole + 1) * share

    def _held(self, index: int) -> np.ndarray:
        return self._window[min(index, self._last)]

    def _decode_through(self, index: int) -> None:
        while self._last < index and not self._ended:
            frame = self._next_frame()
            if frame is None:
                self._ended = True
                return
            self._last += 1
            self._window[self._last] = frame
            self._window.pop(self._last - 4, None)

    def _next_frame(self) -> np.ndarray | None:
        if self._process is None or self._process.stdout is None:
            return None
        size = int(np.prod(self._shape)) * np.dtype(self._dtype).itemsize
        raw = self._process.stdout.read(size)
        if len(raw) < size:
            return None
        pixels = np.frombuffer(raw, self._dtype).reshape(self._shape)
        return pixels.astype(np.float32) / np.iinfo(self._dtype).max

    def close(self) -> None:
        self._window.clear()
        self._last, self._ended = -1, True
        if self._process is not None:
            stop_owned_process(self._process)
            if self._process.stdout is not None:
                self._process.stdout.close()
            self._process = None
