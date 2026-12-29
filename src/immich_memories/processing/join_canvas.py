"""The film's frame as a join draws on it: its planes, its measures, and its colours as the eye
sees them.

Measures are given for a frame whose short side has 1080 pixels, and times in thirtieths of a
second, whatever the film's own size and rate.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.processing.film_light import as_film, as_video, share_kept
from immich_memories.processing.frame_planes import black_of, frame_planes

__all__ = [
    "JOIN_RATE",
    "Canvas",
    "covering",
    "in_light",
    "in_planes",
    "lifted",
    "softened",
    "store",
    "store_light",
    "wash_colours",
]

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

    def darkened(self, frame: np.ndarray, kept: float, shadow: np.ndarray) -> list[np.ndarray]:
        """The planes of a frame with the share `kept` left of what a screen shows of it, and less
        of that where `shadow` lies on it."""
        dark: list[np.ndarray] = []
        room = 876.0 * (64 if self.semi_planar else 1)
        for plane, black in zip(self.planes(frame), self.black(frame), strict=True):
            value = plane.astype(np.float32) - black
            share = covering(shadow, plane) * -kept + kept
            share = share_kept(value / room, share, self.transfer, colour=bool(dark))
            dark.append(black + value * share)
        return dark


def covering(mask: np.ndarray, plane: np.ndarray) -> np.ndarray:
    """A mask of the whole frame at a plane's size, ready to multiply it with."""
    size = (plane.shape[1], plane.shape[0])
    if (mask.shape[1], mask.shape[0]) != size:
        smaller = size[0] < mask.shape[1]
        mask = cv2.resize(mask, size, interpolation=cv2.INTER_AREA if smaller else cv2.INTER_LINEAR)
    return mask if plane.ndim == 2 else mask[..., None]


def store(mixed: np.ndarray, target: np.ndarray) -> None:
    room = np.iinfo(target.dtype)
    whole = np.clip(mixed + 0.5, room.min, room.max)
    # Without its fraction a value below zero would go up, not down.
    np.copyto(target, np.floor(whole) if room.min else whole, casting="unsafe")


def softened(plane: np.ndarray, sigma: float) -> np.ndarray:
    """A plane out of focus, blurred on a smaller copy: soft enough that it shows no less."""
    height, width = plane.shape[:2]
    shrink = max(1, int(sigma / 4))
    size = (max(2, width // shrink), max(2, height // shrink))
    small = cv2.resize(plane, size, interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), max(0.3, sigma / shrink))
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)


# How the film's samples follow the light they stand for.
_GAMMA = 2.2


def in_light(frame: np.ndarray, canvas: Canvas) -> np.ndarray:
    """The frame as red, green and blue light, where 1 is the film's white."""
    planes = [plane.astype(np.float32) for plane in canvas.planes(frame)]
    if len(planes) == 1:
        return cv2.pow(planes[0] / 255, _GAMMA)
    size = (canvas.width, canvas.height)
    chroma = [cv2.resize(plane, size, interpolation=cv2.INTER_LINEAR) for plane in planes[1:]]
    signal = _rgb([planes[0], *chroma], frame, canvas)
    return _power(signal if _has_no_ends(frame) else np.maximum(signal, 0), _GAMMA)


def store_light(light: np.ndarray, target: np.ndarray, canvas: Canvas) -> None:
    light = light.astype(np.float32)
    if _has_no_ends(target):
        signal = _power(light, 1 / _GAMMA)
    else:
        signal = _power(np.maximum(light, 0), 1 / _GAMMA)
        signal = np.minimum(signal, _peak_signal(target, canvas))
    drawn = in_planes(np.moveaxis(signal, 2, 0), target, canvas)
    for plane, out in zip(drawn, canvas.planes(target), strict=True):
        size = (out.shape[1], out.shape[0])
        whole = plane.shape[:2] == out.shape[:2]
        store(plane if whole else cv2.resize(plane, size, interpolation=cv2.INTER_AREA), out)


def _has_no_ends(frame: np.ndarray) -> bool:
    """Whether these are an HDR film's pictures in ordinary video's values (`picture_mix`): lighter
    than white is above 1 there, and a colour ordinary video hasn't got is below 0."""
    return frame.dtype == np.int16


def _power(values: np.ndarray, power: float) -> np.ndarray:
    return np.copysign(cv2.pow(np.abs(values), power), values)


def _peak_signal(frame: np.ndarray, canvas: Canvas) -> float:
    if frame.dtype == np.uint8:
        return 1.0
    black, white, _ = _levels(frame, canvas)
    return (black * 940 / 64 - black) / (white - black)


def wash_colours(frame: np.ndarray, canvas: Canvas) -> list[list[np.ndarray]]:
    """The colours of the picture's own soft background, for its upper and its lower half.

    Each is one value for every plane of the film's frame.
    """
    small = _small_rgb(frame, canvas)
    soft = cv2.GaussianBlur(small, (0, 0), 4.2, borderType=cv2.BORDER_REFLECT)
    if frame.dtype == np.int16:
        # Lighter than white it stays itself: cut off channel by channel, sand turns green.
        soft = soft / np.maximum(1, soft.max(axis=-1, keepdims=True))
    wash = as_film(lifted(as_video(soft, canvas.transfer)), canvas.transfer)
    half = wash.shape[0] // 2
    return [
        in_planes(part.reshape(-1, 3).mean(axis=0), frame, canvas)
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
    """The frame 54 pixels on its short side, as RGB in the film's own values."""
    shrink = 54 / min(canvas.width, canvas.height)
    size = (round(canvas.width * shrink), round(canvas.height * shrink))
    planes = [
        cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        for plane in canvas.planes(frame)
    ]
    return planes[0] / 255 if len(planes) == 1 else _rgb(planes, frame, canvas)


def _rgb(planes: list[np.ndarray], frame: np.ndarray, canvas: Canvas) -> np.ndarray:
    """A frame's planes, all of one size, as RGB where 1 is the film's white."""
    black, white, grey = _levels(frame, canvas)
    red_share, blue_share = _luma_shares(frame)
    luma = (planes[0] - black) / (white - black)
    chroma = np.dstack(planes[1:])
    blue, red = np.moveaxis((chroma - grey) / _chroma_range(white - black), 2, 0)
    r = luma + 2 * (1 - red_share) * red
    b = luma + 2 * (1 - blue_share) * blue
    g = (luma - red_share * r - blue_share * b) / (1 - red_share - blue_share)
    return np.dstack([r, g, b])


def in_planes(rgb: np.ndarray, frame: np.ndarray, canvas: Canvas) -> list[np.ndarray]:
    """Red, green and blue, one value each or a picture each, as the film's planes have them. 1 is
    the film's white."""
    if frame.ndim == 3:
        return [np.moveaxis(np.asarray(rgb), 0, -1) * 255]
    black, white, grey = _levels(frame, canvas)
    red_share, blue_share = _luma_shares(frame)
    r, g, b = rgb
    luma = red_share * r + (1 - red_share - blue_share) * g + blue_share * b
    room = _chroma_range(white - black)
    blue = grey + room * (b - luma) / (2 * (1 - blue_share))
    red = grey + room * (r - luma) / (2 * (1 - red_share))
    if canvas.semi_planar:
        chroma = np.moveaxis(np.array([blue, red], np.float32), 0, -1)
        return [np.asarray(black + luma * (white - black)), chroma]
    return [np.asarray(plane) for plane in (black + luma * (white - black), blue, red)]


def _levels(frame: np.ndarray, canvas: Canvas) -> tuple[float, float, float]:
    """Black, the top of the range and grey, as this frame's samples have them."""
    if frame.dtype == np.uint8:
        return 16.0, 235.0, 128.0
    shift = 64.0 if canvas.semi_planar else 1.0
    return 64.0 * shift, 940.0 * shift, 512.0 * shift


def _chroma_range(luma_range: float) -> float:
    """Limited range gives chroma 224 steps for luma's 219."""
    return luma_range * 224 / 219


def _luma_shares(frame: np.ndarray) -> tuple[float, float]:
    # Signed samples are an HDR film's in ordinary video's values (`picture_mix`).
    return _LUMA_2020 if frame.dtype == np.uint16 else _LUMA_709
