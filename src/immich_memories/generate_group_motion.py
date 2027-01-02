"""Play prepared video windows inside the closing wall in the film's colour."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from immich_memories.photos.photo_pipeline import FilmStill, film_rgb_filters
from immich_memories.processing.assembly_config import AssemblyClip, get_rotation_filter
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_runner import read_frames_from_ffmpeg
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hdr_utilities import get_hdr_conversion_filter
from immich_memories.processing.picture_mix import OrdinaryRgb
from immich_memories.processing.probe_cache import VideoProbe


@dataclass(frozen=True)
class MovingTile:
    """A selected interval. Only the shot that opens the wall supplies any sound."""

    clip: AssemblyClip
    probe: VideoProbe
    plan: EncodingPlan
    box: tuple[int, int]
    fps: int

    @property
    def sound(self) -> AssemblyClip | None:
        return self.clip if self.probe.has_audio and not self.clip.sound_off else None

    def first(self) -> FilmStill:
        """One frame for the wall's geometry and its blurred backing."""
        fmt, _, vf = film_rgb_filters(self.plan, hdr=self.plan.hdr)
        [pixels] = self._frames(1)
        return FilmStill(pixels, self.plan, fmt, vf)

    def play(self, frames: int) -> Iterator[np.ndarray]:
        """Play at the original rate, spreading a shorter tile over the whole wall."""
        count = min(frames, int(self.clip.duration * self.fps + 1e-6))
        space = OrdinaryRgb(self.plan.target_transfer.value) if self.plan.hdr else None
        for n, pixels in enumerate(self._frames(count)):
            ordinary = space.there(pixels) if space else pixels
            for _ in range(n * frames // count, (n + 1) * frames // count):
                yield ordinary

    def _frames(self, count: int) -> Iterator[np.ndarray]:
        size = self.probe.resolution
        if not size or count <= 0:
            raise CannotDraw("A moving tile has no playable frames")
        turn = self.clip.rotation_override or 0
        width, height = reversed(size) if turn in {90, 270} else size
        scale = min(1.0, self.box[0] / width, self.box[1] / height)
        width, height = 2 * round(width * scale / 2), 2 * round(height * scale / 2)
        convert = get_hdr_conversion_filter(
            self.probe.hdr_type,
            self.plan.target_transfer.value if self.plan.hdr else "sdr",
            self.probe.color_primaries,
            required=True,
        )
        _, to_rgb, _ = film_rgb_filters(self.plan, hdr=self.plan.hdr)
        rotation = get_rotation_filter(turn)
        filters = [
            "setpts=PTS-STARTPTS",
            f"fps={self.fps}:eof_action=pass",
            rotation,
            f"scale={width}:{height}{convert}",
            to_rgb,
        ]
        command = [
            "ffmpeg", "-nostdin", "-v", "error", "-ss", str(self.clip.input_seek),
            "-t", str(self.clip.duration), "-i", str(self.clip.path), "-an",
            "-vf", ",".join(filter(None, filters)), "-frames:v", str(count),
            "-f", "rawvideo", "pipe:1",
        ]  # fmt: skip
        dtype = np.uint16 if self.plan.hdr else np.uint8
        frame_bytes = width * height * 3 * np.dtype(dtype).itemsize
        # One decoder per playing tile, keeping a single frame of each in the painter.
        for raw in read_frames_from_ffmpeg(with_cpu_threads(command, cpus=1), frame_bytes):
            yield np.frombuffer(raw, dtype).reshape(height, width, 3)
