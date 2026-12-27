"""A decoded frame as its planes, whatever layout the film's frames arrive in."""

from __future__ import annotations

import numpy as np

__all__ = ["black_of", "frame_planes"]


def frame_planes(
    frame: np.ndarray, width: int, height: int, semi_planar: bool = False
) -> list[np.ndarray]:
    """The frame's planes as views: one for RGB, luma and chroma for the flat 4:2:0 layouts."""
    if frame.ndim == 3:
        return [frame]
    luma, chroma = frame[: width * height], frame[width * height :]
    halves = (height // 2, width // 2)
    if semi_planar:
        return [luma.reshape(height, width), chroma.reshape(*halves, 2)]
    half = halves[0] * halves[1]
    return [
        luma.reshape(height, width),
        chroma[:half].reshape(halves),
        chroma[half:].reshape(halves),
    ]


def black_of(planes: list[np.ndarray], semi_planar: bool = False) -> list[int]:
    """The value black has in each of these planes."""
    if len(planes) == 1:
        return [0]
    if planes[0].dtype == np.uint8:
        return [16] + [128] * (len(planes) - 1)
    # P010 keeps its 10 bits at the top of each sample.
    shift = 6 if semi_planar else 0
    return [64 << shift] + [512 << shift] * (len(planes) - 1)
