"""The film's frame as a join draws on it: its planes, its measures, and its colours as the eye
sees them.

Measures are given for a frame whose short side has 1080 pixels, and times in thirtieths of a
second, whatever the film's own size and rate.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.processing.frame_planes import black_of, frame_planes
from immich_memories.processing.hdr_utilities import WHITE_10BIT

__all__ = ["JOIN_RATE", "Canvas", "covering", "lifted", "store", "wash_colours"]

# Joins are timed in frames of this rate.
JOIN_RATE = 30.0
_SHORT_SIDE = 1080.0
# Red and blue in luma: BT.709 for SDR, BT.2020 for HDR.
_LUMA_709 = (0.2126, 0.0722)
_LUMA_2020 = (0.2627, 0.0593)


@dataclass(frozen=True, slots=True)
class Canvas:
    width: int
    height: int
    fps: float
    semi_planar: bool = False
    transfer: str | None = None

    @property
    def scale(self) -> float:
        """Pixels of this frame to one of a frame 1080 pixels on its short side."""
        return min(self.width, self.height) / _SHORT_SIDE

    @property
    def frame_units(self) -> tuple[float, float]:
        """The frame's own size in those pixels."""
        return self.width / self.scale, self.height / self.scale

    def planes(self, frame: np.ndarray) -> list[np.ndarray]:
        return frame_planes(frame, self.width, self.height, self.semi_planar)

    def black(self, frame: np.ndarray) -> list[int]:
        return black_of(self.planes(frame), self.semi_planar)


def covering(mask: np.ndarray, plane: np.ndarray) -> np.ndarray:
    """A mask of the whole frame at a plane's size, ready to multiply it with."""
    size = (plane.shape[1], plane.shape[0])
    if (mask.shape[1], mask.shape[0]) != size:
        smaller = size[0] < mask.shape[1]
        mask = cv2.resize(mask, size, interpolation=cv2.INTER_AREA if smaller else cv2.INTER_LINEAR)
    return mask if plane.ndim == 2 else mask[..., None]


def store(mixed: np.ndarray, target: np.ndarray) -> None:
    top = np.iinfo(target.dtype).max
    np.copyto(target, np.clip(mixed + 0.5, 0, top), casting="unsafe")


def wash_colours(frame: np.ndarray, canvas: Canvas) -> list[list[np.ndarray]]:
    """The colours of the picture's own soft background, for its upper and its lower half.

    Each is one value for every plane of the film's frame.
    """
    small = _small_rgb(frame, canvas)
    wash = lifted(cv2.GaussianBlur(small, (0, 0), 4.2, borderType=cv2.BORDER_REFLECT))
    half = wash.shape[0] // 2
    return [
        _in_planes(part.reshape(-1, 3).mean(axis=0), frame, canvas)
        for part in (wash[:half], wash[half:])
    ]


def lifted(rgb: np.ndarray) -> np.ndarray:
    """Bright enough never to look like a black bar, with a little more colour."""
    lab = cv2.cvtColor(np.clip(rgb, 0, 1).astype(np.float32), cv2.COLOR_RGB2LAB)
    light = lab[..., 0]
    middle = float(light.mean())
    lab[..., 0] = np.clip(max(60.0, min(78.0, middle)) + (light - middle) * 0.7, 34, 93)
    lab[..., 1:] *= 1.15
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)


def _small_rgb(frame: np.ndarray, canvas: Canvas) -> np.ndarray:
    """The frame 54 pixels on its short side, as RGB where 1 is the film's white."""
    shrink = 54 / min(canvas.width, canvas.height)
    size = (round(canvas.width * shrink), round(canvas.height * shrink))
    planes = [
        cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        for plane in canvas.planes(frame)
    ]
    if len(planes) == 1:
        return planes[0] / 255
    black, white, grey = _levels(frame, canvas)
    red_share, blue_share = _luma_shares(frame)
    luma = (planes[0] - black) / (white - black)
    chroma = np.dstack(planes[1:])
    blue, red = np.moveaxis((chroma - grey) / _chroma_range(white - black), 2, 0)
    r = luma + 2 * (1 - red_share) * red
    b = luma + 2 * (1 - blue_share) * blue
    g = (luma - red_share * r - blue_share * b) / (1 - red_share - blue_share)
    return np.dstack([r, g, b])


def _in_planes(rgb: np.ndarray, frame: np.ndarray, canvas: Canvas) -> list[np.ndarray]:
    if frame.ndim == 3:
        return [rgb * 255]
    black, white, grey = _levels(frame, canvas)
    red_share, blue_share = _luma_shares(frame)
    r, g, b = rgb
    luma = red_share * r + (1 - red_share - blue_share) * g + blue_share * b
    room = _chroma_range(white - black)
    blue = grey + room * (b - luma) / (2 * (1 - blue_share))
    red = grey + room * (r - luma) / (2 * (1 - red_share))
    if canvas.semi_planar:
        return [np.asarray(black + luma * (white - black)), np.array([blue, red], np.float32)]
    return [np.asarray(plane) for plane in (black + luma * (white - black), blue, red)]


def _levels(frame: np.ndarray, canvas: Canvas) -> tuple[float, float, float]:
    """Black, the film's reference white and grey, as this frame's samples have them."""
    if frame.dtype == np.uint8:
        return 16.0, 235.0, 128.0
    shift = 64.0 if canvas.semi_planar else 1.0
    white = WHITE_10BIT.get(canvas.transfer or "sdr", WHITE_10BIT["sdr"])
    return 64.0 * shift, white * shift, 512.0 * shift


def _chroma_range(luma_range: float) -> float:
    """Limited range gives chroma 224 steps for luma's 219."""
    return luma_range * 224 / 219


def _luma_shares(frame: np.ndarray) -> tuple[float, float]:
    return _LUMA_709 if frame.dtype == np.uint8 else _LUMA_2020
