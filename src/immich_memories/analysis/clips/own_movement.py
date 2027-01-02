"""What moves by itself between two pictures of a video, whatever the camera does.

A walk with a phone changes the whole picture all the time, and an empty road seen from a turning
camera changes as much as one with riders on it. So the camera is taken out first: the shift, the
zoom and the turn that explain most of the picture. What they don't explain moved by itself.
"""

from __future__ import annotations

import cv2
import numpy as np

# Pixels between two points that are followed.
_APART = 4
# An edge this strong can be followed; plain sky and walls can't.
_EDGE = 20.0
_FEWEST_POINTS = 30
# One wrong point must not count for more than this share of the picture's width.
_FARTHEST = 0.05


def own_movement(before: np.ndarray, after: np.ndarray) -> float:
    """How far the points of a small grey picture moved by themselves, on average, in % of its
    width."""
    return _fit(before, after)[0]


def camera_shift(before: np.ndarray, after: np.ndarray) -> tuple[float, float]:
    """How far the view shifted right and down at its centre, in % of its width."""
    return _fit(before, after)[1]


def _fit(before: np.ndarray, after: np.ndarray) -> tuple[float, tuple[float, float]]:
    high, wide = before.shape
    flow = cv2.calcOpticalFlowFarneback(before, after, None, 0.5, 3, 11, 2, 5, 1.1, 0)
    y, x = np.mgrid[_APART // 2 : high : _APART, _APART // 2 : wide : _APART]
    edges = np.hypot(cv2.Sobel(before, cv2.CV_32F, 1, 0), cv2.Sobel(before, cv2.CV_32F, 0, 1))
    followed = edges[y, x].ravel() > _EDGE
    if followed.sum() < _FEWEST_POINTS:
        return 0.0, (0.0, 0.0)
    moved = flow[y, x].reshape(-1, 2)
    points = np.column_stack([x.ravel() - wide / 2, y.ravel() - high / 2, np.ones(x.size)])
    camera, left = followed, np.zeros(x.size)
    for _ in range(4):
        fit = np.linalg.lstsq(points[camera], moved[camera], rcond=None)[0]
        left = np.linalg.norm(moved - points @ fit, axis=1)
        camera = followed & (left <= max(0.3, 2 * float(np.median(left[followed]))))
        if camera.sum() < _FEWEST_POINTS:
            break
    own = float(np.where(followed, np.minimum(left, wide * _FARTHEST), 0).mean()) / wide * 100
    dx, dy = fit[2] * 100 / wide
    return own, (float(dx), float(dy))
