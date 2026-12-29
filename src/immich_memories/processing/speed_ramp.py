"""A video shot that runs up fast and slows down where something happens, eased all the way.

The speed is given as keys, (second of the clip, speed), and goes from one to the next without a
step. In the fast part each frame is the mean of several moments, so somebody running streaks as
in a photo instead of jumping. In the slow part the pictures in between are made by moving the
pixels along the measured movement, so it glides instead of showing each frame twice.

Everything is worked out on the processor, on the clip's own colour planes: an HDR clip stays HDR,
and nothing is converted. A few frames are held at a time, however long the clip is.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from itertools import chain
from pathlib import Path

import cv2
import numpy as np

from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.probe_cache import ProbeCache, VideoProbe

__all__ = ["SPEED_RAMP", "Key", "draw_ramp", "fitted_keys", "ramp_seconds", "ramp_times"]

# What a plan calls it.
SPEED_RAMP = "speed-ramp"

# (second of the clip, speed there): 1 is as it was filmed, 2 twice as fast.
Key = tuple[float, float]

# From this speed on a frame is blurred, over this share of its own time, from so many moments.
_BLURRED_FROM = 1.3
_SHUTTER = 0.4
_MOMENTS = 9
# How much of the time left is played before the ramp; the rest comes after it.
_LEAD_SHARE, _LONGEST_LEAD = 0.4, 0.45
# Closer to a frame of the clip than this, the frame itself is shown.
_ON_A_FRAME = 0.02
# The movement is measured on a copy with this short side.
_FLOW_SIDE = 540
# A clip shot in slow motion has far more frames than a film shows.
_MOST_FRAMES_A_SECOND = 60.0
_STEP = 1e-4


def ramp_times(keys: Sequence[Key], fps: float) -> tuple[np.ndarray, np.ndarray]:
    """The second of the clip each frame of the film shows, and how fast it plays there."""
    seconds, speeds = np.array(keys, dtype=float).T
    source = np.arange(seconds[0], seconds[-1], _STEP)
    before = np.clip(np.searchsorted(seconds, source, "right") - 1, 0, len(seconds) - 2)
    along = (source - seconds[before]) / (seconds[before + 1] - seconds[before])
    eased = along**3 * (along * (6 * along - 15) + 10)
    speed = np.exp(np.log(speeds[before]) * (1 - eased) + np.log(speeds[before + 1]) * eased)
    film = np.concatenate([[0.0], np.cumsum(_STEP / speed)[:-1]])
    shown = np.arange(0, film[-1], 1 / fps)
    return np.interp(shown, film, source), np.interp(shown, film, speed)


def fitted_keys(
    keys: Sequence[Key], seconds: float, first: float, last: float, fps: float
) -> tuple[Key, ...] | None:
    """The keys with normal speed before and after them, so that all of it lasts ``seconds``, or
    less where the footage from ``first`` to ``last`` runs out.

    None when the ramp itself doesn't fit."""
    starts, ends = keys[0][0], keys[-1][0]
    room = seconds - ramp_seconds(keys, fps)
    if room < 0 or starts < first or ends > last:
        return None
    lead = min(_LONGEST_LEAD, starts - first, room * _LEAD_SHARE)
    tail = min(room - lead, last - ends)
    # What the end can't give, the start does.
    lead = min(room - tail, starts - first)
    before = [(starts - lead, 1.0)] if lead > 0.03 else []
    after = [(ends + tail, 1.0)] if tail > 0.03 else []
    return (*before, *keys, *after)


def ramp_seconds(keys: Sequence[Key], fps: float) -> float:
    """How long these keys last in the film."""
    return (len(ramp_times(keys, fps)[0]) - 1) / fps


def draw_ramp(
    clip: Path,
    keys: Sequence[Key],
    output: Path,
    *,
    fps: float,
    fits: tuple[int, int] | None = None,
) -> int:
    """Draw the clip at the speeds of its keys, without sound, and return how many frames it has.

    ``fits`` is the film's canvas: a larger picture is made smaller, to still cover it. Raises
    OSError or CalledProcessError when FFmpeg can't read the clip or write the film."""
    probe = ProbeCache().get(clip)
    at, speed = ramp_times(keys, fps)
    footage = _Footage(clip, probe, keys[0][0], keys[-1][0], fits)
    with footage, _writer(output, probe, footage, fps) as write:
        for second, fast in zip(at, speed, strict=True):
            write(
                footage.streaked(second, fast * _SHUTTER / fps)
                if fast > _BLURRED_FROM
                else footage.at(second)
            )
    return len(at)


class _Footage:
    """A stretch of a clip at an even rate, and any moment of it, asked for in order."""

    def __init__(
        self,
        clip: Path,
        probe: VideoProbe,
        start: float,
        end: float,
        fits: tuple[int, int] | None,
    ) -> None:
        self.size = _shown_size(probe, fits)
        self.form = "yuv420p10le" if (probe.bit_depth or 8) > 8 else "yuv420p"
        self._type = np.uint16 if self.form.endswith("10le") else np.uint8
        self._rate = min(probe.fps or 30.0, _MOST_FRAMES_A_SECOND)
        # On the first frame of the even rate that isn't after the start.
        opening = int(start * self._rate + 1e-6)
        self._start = opening / self._rate
        width, height = self.size
        # A little more than asked: the last moment lies between two frames.
        chain = (
            f"setpts=PTS-STARTPTS,fps={self._rate:.6f}:start_time=0,"
            f"trim=start={max(0.0, opening - 0.5) / self._rate:.6f}:end={end + 0.1:.6f},"
            f"scale={width}:{height}:flags=lanczos:out_range=tv,format={self.form}"
        )
        self._decoder = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            with_cpu_threads(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(clip), "-map", "0:v:0", "-vf"]
                + [chain, "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._frames: dict[int, list[np.ndarray]] = {}
        self._greys: dict[int, np.ndarray] = {}
        self._moves: dict[int, list[tuple[np.ndarray, np.ndarray]]] = {}
        self._read = 0
        self._ended = False
        self._flow = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_FAST)

    def __enter__(self) -> _Footage:
        return self

    def __exit__(self, *_: object) -> None:
        self._decoder.kill()
        self._decoder.communicate()

    def at(self, second: float) -> list[np.ndarray]:
        """The picture at this second of the clip, as its three planes."""
        position = max(0.0, (second - self._start) * self._rate)
        index = int(position)
        self._hold(index, index + 1)
        index = min(index, self._read - 1)
        past = position - index
        if past < _ON_A_FRAME or index + 1 >= self._read:
            return self._frames[index]
        if past > 1 - _ON_A_FRAME:
            return self._frames[index + 1]
        return self._between(index, past)

    def streaked(self, second: float, spread: float) -> list[np.ndarray]:
        """The mean of the moments in ``spread`` seconds around this one."""
        moments = second + spread * np.linspace(-0.5, 0.5, _MOMENTS)
        self._hold(int(max(0.0, (moments[0] - self._start) * self._rate)), 0)
        total = [np.zeros(plane.shape, np.float32) for plane in self.at(moments[0])]
        for moment in moments:
            for whole, plane in zip(total, self.at(moment), strict=True):
                cv2.accumulate(plane, whole)
        return [np.round(whole / _MOMENTS).astype(self._type) for whole in total]

    def _hold(self, first: int, last: int) -> None:
        """Read up to the frame ``last`` and let go of what lies before ``first``."""
        while self._read <= last and not self._ended:
            planes = self._next()
            if planes is None:
                self._ended = True
                break
            self._frames[self._read] = planes
            self._read += 1
        if not self._frames:
            raise OSError("The clip has no pictures where the ramp starts")
        # Nine moments go back and forth over a few frames.
        kept = min(first, self._read - 1) - 4
        for held in (self._frames, self._greys, self._moves):
            for index in [index for index in held if index < kept]:
                del held[index]

    def _next(self) -> list[np.ndarray] | None:
        width, height = self.size
        size = width * height * 3 // 2 * np.dtype(self._type).itemsize
        assert self._decoder.stdout is not None  # noqa: S101
        data = self._decoder.stdout.read(size)
        if len(data) < size:
            return None
        flat = np.frombuffer(data, self._type)
        luma, chroma = width * height, width * height // 4
        half = (height // 2, width // 2)
        return [
            flat[:luma].reshape(height, width),
            flat[luma : luma + chroma].reshape(half),
            flat[luma + chroma :].reshape(half),
        ]

    def _between(self, index: int, past: float) -> list[np.ndarray]:
        """The picture between two frames: each is moved its part of the way, and they are mixed."""
        if index not in self._moves:
            one, other = self._grey(index), self._grey(index + 1)
            blank = np.zeros((*one.shape, 2), np.float32)
            forth = np.asarray(self._flow.calc(one, other, blank.copy()))
            back = np.asarray(self._flow.calc(other, one, blank))
            sizes = [plane.shape for plane in self._frames[index][:2]]
            # The two colour planes have one size, and move together.
            self._moves[index] = [(_enlarged(forth, size), _enlarged(back, size)) for size in sizes]
        (luma, *colour), (next_luma, *next_colour) = self._frames[index], self._frames[index + 1]
        lights, colours = (
            _between_two(one, other, moves, past)
            for one, other, moves in (
                (luma, next_luma, self._moves[index][0]),
                (cv2.merge(colour), cv2.merge(next_colour), self._moves[index][1]),
            )
        )
        return [lights, *cv2.split(colours)]

    def _grey(self, index: int) -> np.ndarray:
        if index not in self._greys:
            luma = self._frames[index][0]
            if luma.dtype == np.uint16:
                luma = (luma >> 2).astype(np.uint8)
            scale = min(1.0, _FLOW_SIDE / min(luma.shape))
            self._greys[index] = np.ascontiguousarray(
                cv2.resize(luma, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            )
        return self._greys[index]


def _enlarged(flow: np.ndarray, size: tuple[int, ...]) -> np.ndarray:
    """A measured movement at the size of a plane, in its pixels."""
    height, width = size
    larger = cv2.resize(flow, (width, height), interpolation=cv2.INTER_LINEAR)
    return cv2.multiply(larger, (width / flow.shape[1], height / flow.shape[0], 0, 0))


def _between_two(
    one: np.ndarray, other: np.ndarray, moves: tuple[np.ndarray, np.ndarray], past: float
) -> np.ndarray:
    forth, back = moves
    return cv2.addWeighted(
        _moved(one, forth, past), 1 - past, _moved(other, back, 1 - past), past, 0
    )


def _moved(plane: np.ndarray, flow: np.ndarray, share: float) -> np.ndarray:
    from_there = cv2.scaleAdd(flow, -share, _grid(plane.shape[1], plane.shape[0]))
    return cv2.remap(plane, from_there, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


@lru_cache(maxsize=2)
def _grid(width: int, height: int) -> np.ndarray:
    """Where every pixel of a plane is: across, then down."""
    across, down = np.meshgrid(
        np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32)
    )
    return np.dstack([across, down])


def _shown_size(probe: VideoProbe, fits: tuple[int, int] | None) -> tuple[int, int]:
    """The clip's upright size, made smaller to what the canvas can show of it."""
    size = probe.resolution
    if size is None:
        raise OSError("The clip has no picture")
    scale = 1.0 if fits is None else min(1.0, max(fits[0] / size[0], fits[1] / size[1]))
    width, height = (max(2, round(side * scale / 2) * 2) for side in size)
    return width, height


@contextmanager
def _writer(output: Path, probe: VideoProbe, footage: _Footage, fps: float) -> Iterator:
    """Writes frames without loss, tagged with the colours of the clip they come from."""
    width, height = footage.size
    hdr = probe.hdr_type is not None
    colours = {
        "-colorspace": "bt2020nc" if hdr else "bt709",
        "-color_primaries": probe.color_primaries or "bt709",
        "-color_trc": probe.color_transfer or "bt709",
    }
    tags = list(chain.from_iterable(colours.items()))
    encoder = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        with_cpu_threads(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", footage.form]
            + ["-s", f"{width}x{height}", "-r", f"{fps:.6f}", "-color_range", "tv", *tags]
            + ["-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0"]
            + ["-pix_fmt", footage.form, "-color_range", "tv", *tags, str(output)]
        ).copy(),
        stdin=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    pipe = encoder.stdin
    assert pipe is not None  # noqa: S101

    def write(planes: list[np.ndarray]) -> None:
        for plane in planes:
            pipe.write(np.ascontiguousarray(plane).data)

    try:
        yield write
        pipe.close()
        if encoder.wait() != 0:
            raise subprocess.CalledProcessError(encoder.returncode, "ffmpeg")
    finally:
        if encoder.poll() is None:
            encoder.kill()
            encoder.wait()
