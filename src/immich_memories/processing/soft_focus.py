"""A picture losing its focus until only its colours and light are left, frame by frame.

A film whose cards lie over its own pictures goes in and out of them through this blur
(`card_joins`), the cards stand on it (`picture_cards`), and the film ends on it
(`titles.last_picture`). It works on frames as they are decoded, in any layout, so nothing is
converted on the way.
"""

from __future__ import annotations

import cv2
import numpy as np

from immich_memories.processing.frame_planes import frame_planes

__all__ = ["DARKER", "SOFTEST", "SoftFocus", "blurred", "darker", "small_size", "soft_and_dark"]

# The blur is made on a copy whose short side is about this many pixels: it holds no detail
# to lose, and a 4K frame then costs what a 1080p one does.
_SMALL_SIDE = 270
# At its softest, as a share of the short side: a face that fills a third of it is a patch.
SOFTEST = 52 / 1080
# How much darker a picture gets behind words, so white reads on a light sky.
DARKER = 0.26
# The first of the way goes from the picture itself to the small copy, still nearly sharp.
_HANDOVER = 0.15
# A blur this small, as a share of the short side, is not drawn.
_UNSEEN = 0.6 / 1080
# A blur by any share is made on a copy this many of its own widths smaller.
_COPY = 4


def small_size(width: int, height: int) -> tuple[int, int]:
    """The size of the copy a frame is blurred on."""
    shrink = max(1, min(width, height) // _SMALL_SIDE)
    return max(2, width // shrink), max(2, height // shrink)


def blurred(small: np.ndarray, amount: float = 1.0) -> np.ndarray:
    """A small copy out of focus by this share of the softest."""
    sigma = max(0.5, SOFTEST * amount * min(small.shape[:2]))
    return cv2.GaussianBlur(small, (0, 0), sigma)


class SoftFocus:
    """Takes a film's frames out of focus, by any share of the way."""

    def __init__(self, width: int, height: int, semi_planar: bool = False) -> None:
        self._width, self._height = width, height
        self._semi_planar = semi_planar
        self._small = small_size(width, height)

    def soften(self, frame: np.ndarray, amount: float, out: np.ndarray) -> None:
        """Write `frame` out of focus into `out`: 0 is the frame itself, 1 only its colours."""
        if amount <= 0:
            np.copyto(out, frame)
            return
        shape = (self._width, self._height, self._semi_planar)
        kept = max(0.0, 1.0 - amount / _HANDOVER)
        for plane, target in zip(
            frame_planes(frame, *shape), frame_planes(out, *shape), strict=True
        ):
            small = cv2.resize(plane, self._small, interpolation=cv2.INTER_AREA)
            size = (plane.shape[1], plane.shape[0])
            soft = cv2.resize(blurred(small, amount), size, interpolation=cv2.INTER_LINEAR)
            cv2.addWeighted(plane, kept, soft, 1.0 - kept, 0.0, dst=target)


def soft_and_dark(
    frame: np.ndarray,
    out: np.ndarray,
    size: tuple[int, int],
    softness: float,
    dark: float,
    transfer: str | None,
    semi_planar: bool = False,
) -> None:
    """Write a flat 4:2:0 `frame` into `out`, blurred by `softness` (a share of the short side) and with the
    share `dark` of its light gone."""
    planes = zip(
        frame_planes(frame, *size, semi_planar), frame_planes(out, *size, semi_planar), strict=True
    )
    for at, (plane, target) in enumerate(planes):
        soft = plane if softness <= _UNSEEN else _blur(plane, softness * min(plane.shape[:2]))
        target[...] = _dimmed(soft, 1 - dark, transfer, luma=at == 0, semi_planar=semi_planar)


def _blur(plane: np.ndarray, sigma: float) -> np.ndarray:
    height, width = plane.shape[:2]
    shrink = max(1, int(sigma / _COPY))
    small = cv2.resize(
        plane, (max(2, width // shrink), max(2, height // shrink)), interpolation=cv2.INTER_AREA
    )
    soft = cv2.GaussianBlur(small, (0, 0), max(0.3, sigma / shrink))
    return cv2.resize(soft, (width, height), interpolation=cv2.INTER_CUBIC)


def _dimmed(
    plane: np.ndarray, kept: float, transfer: str | None, *, luma: bool, semi_planar: bool
) -> np.ndarray:
    if kept >= 1:
        return plane
    if plane.dtype == np.uint8:
        return cv2.addWeighted(plane, kept, plane, 0.0, (16 if luma else 128) * (1 - kept))
    # P010 keeps its 10 bits at the top of each sample.
    unit = 64 if semi_planar else 1
    if transfer == "pq" and luma:
        code = (np.arange(1024) - 64) / 876
        # WHY: at no light the curve is not quite zero, and black must stay black.
        table = np.round(64 + 876 * np.where(code <= 0, 0, darker(code, kept, "pq")))
        return (table.astype(np.uint16) * unit)[np.minimum(plane // unit, 1023)]
    if transfer == "pq":
        # Colour follows the code of the light, which barely moves: a tenth at most.
        kept = kept**0.33
    return cv2.addWeighted(plane, kept, plane, 0.0, (64 if luma else 512) * unit * (1 - kept))


_M1, _M2 = 2610 / 16384, 2523 / 32
_C1, _C2, _C3 = 3424 / 4096, 2413 / 128, 2392 / 128


def darker(code: np.ndarray, kept: float, transfer: str | None) -> np.ndarray:
    """Values of a film's transfer (0 to 1) with this share left of what a screen shows."""
    if transfer != "pq":
        return code * kept
    # WHY: PQ counts light in steps of the eye, so a share of its code is far darker than the
    # same share of any other film's. The light itself loses the same share.
    power = np.clip(code, 0, 1) ** (1 / _M2)
    light = (np.maximum(power - _C1, 0) / (_C2 - _C3 * power)) ** (1 / _M1) * kept**2.2
    power = light**_M1
    return ((_C1 + _C2 * power) / (1 + _C3 * power)) ** _M2
