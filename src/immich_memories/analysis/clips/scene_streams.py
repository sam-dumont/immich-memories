"""Whether a scene goes by the camera at all: read before anybody is looked for on a video."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise, starmap

import cv2
import numpy as np

__all__ = ["goes_by"]

# The picture's short side while it is measured, and the pixels that become one spot of it.
_SHORT, _SPOT = 96, 8
# Steps before a sample, and after it, that say whether it goes by there.
_AROUND = 8
# From this speed on it does, in short sides of the picture a second.
_GOING = 0.15


def goes_by(frames: Sequence[np.ndarray] | np.ndarray, rate: float) -> np.ndarray:
    """For each of these RGB pictures, `rate` a second, whether the scene goes by in the second
    before it or after it."""
    small = [_small(frame) for frame in frames]
    if len(small) <= _AROUND:
        return np.zeros(len(small), bool)
    steps = np.stack(list(starmap(_step, pairwise(small)))) * rate / _SHORT
    last = len(steps) - _AROUND
    going = [_speed(steps[n : n + _AROUND]) >= _GOING for n in range(last + 1)]
    return np.array([going[max(0, n - _AROUND)] or going[min(n, last)] for n in range(len(small))])


def _step(one: np.ndarray, other: np.ndarray) -> np.ndarray:
    high, wide = one.shape
    flow = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    moved = flow.calc(one, other, np.zeros((high, wide, 2), np.float32))
    return cv2.resize(moved, (wide // _SPOT, high // _SPOT), interpolation=cv2.INTER_AREA)


def _small(frame: np.ndarray) -> np.ndarray:
    high, wide = frame.shape[:2]
    scale = _SHORT / min(high, wide)
    grey = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    return cv2.resize(
        grey, (round(wide * scale), round(high * scale)), interpolation=cv2.INTER_AREA
    )


def _speed(steps: np.ndarray) -> float:
    usual = np.median(steps, axis=0)
    return float(np.percentile(np.linalg.norm(usual, axis=-1), 80))
