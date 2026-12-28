"""What fills the bands round a photo in a film with effects: its own colours, soft and light.

It stands still, and it is never dark, so a night picture doesn't get two black bars.
"""

from __future__ import annotations

import cv2
import numpy as np

from immich_memories.processing.join_canvas import lifted

__all__ = ["light_background"]

_SHORT_SIDE = 54
# A little noise, so that a slow gradient shows no steps.
_GRAIN = 0.9 / 255


def light_background(
    picture: np.ndarray, canvas: tuple[int, int], *, linear_white: float | None = None
) -> np.ndarray:
    """The background of an RGB ``picture``, at the canvas's size and the picture's own depth.

    ``linear_white`` is where white sits in a picture stored as linear light (an HDR photo);
    without it the picture is sRGB.
    """
    width, height = canvas
    top = float(np.iinfo(picture.dtype).max)
    shrink = _SHORT_SIDE / min(canvas)
    size = (round(width * shrink), round(height * shrink))
    small = cv2.resize(_middle_of(picture, width / height), size, interpolation=cv2.INTER_AREA)
    shown = small.astype(np.float32) / top
    if linear_white is not None:
        # WHY: a colour brighter than white is made darker as a whole. Cut off channel by channel,
        # an orange wall in the sun turns green.
        light = shown / linear_white
        shown = _encoded(light / np.maximum(1, light.max(axis=-1, keepdims=True)))
    wash = lifted(cv2.GaussianBlur(shown, (0, 0), 4.2, borderType=cv2.BORDER_REFLECT))
    large = cv2.resize(wash, (width, height), interpolation=cv2.INTER_CUBIC)
    large = cv2.GaussianBlur(large, (0, 0), 12 * min(canvas) / 1080)
    grain = np.random.default_rng(0).normal(0, _GRAIN, (height, width, 1)).astype(np.float32)
    large = np.clip(large + grain, 0, 1)
    if linear_white is not None:
        large = _decoded(large) * linear_white
    return np.clip(np.rint(large * top), 0, top).astype(picture.dtype)


def _middle_of(picture: np.ndarray, shape: float) -> np.ndarray:
    high, wide = picture.shape[:2]
    width = max(1, round(min(wide, high * shape)))
    height = max(1, round(min(high, wide / shape)))
    top, left = (high - height) // 2, (wide - width) // 2
    return picture[top : top + height, left : left + width]


def _encoded(light: np.ndarray) -> np.ndarray:
    curve = 1.055 * np.power(light, 1 / 2.4) - 0.055
    return np.where(light <= 0.0031308, light * 12.92, curve).astype(np.float32)


def _decoded(shown: np.ndarray) -> np.ndarray:
    curve = np.power((shown + 0.055) / 1.055, 2.4)
    return np.where(shown <= 0.04045, shown / 12.92, curve).astype(np.float32)
