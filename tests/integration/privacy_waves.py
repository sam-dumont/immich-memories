"""Pictures of waves, to measure how much of a picture privacy mode's blur leaves.

The waves are as long, in film pixels, whatever the size of the file that holds them, so two
sources shown at one size in the film look the same there, and must once blurred too.
"""

from __future__ import annotations

import numpy as np

# Long enough that the right blur leaves part of them: a weaker or a stronger one shows.
READABLE_WAVES = 130
# The waves' standard deviation in the source and their mean, in 8-bit luma levels.
DRAWN = 40.0
GREY = 126


def fitted(source: tuple[int, int], film: tuple[int, int]) -> tuple[float, float]:
    """The size a source is shown at inside the film."""
    scale = min(film[0] / source[0], film[1] / source[1])
    return source[0] * scale, source[1] * scale


def waves(size: tuple[int, int], per_pixel: float, length: int = READABLE_WAVES) -> np.ndarray:
    """Luma of waves `length` film pixels long, `per_pixel` film pixels to one of the source."""
    across, down = (
        np.cos(2 * np.pi * (np.arange(side) + 0.5) * per_pixel / length) for side in size
    )
    return GREY + DRAWN * (across[None, :] + down[:, None])


def middle(frame: np.ndarray) -> np.ndarray:
    """Two waves each way about the film's centre."""
    y, x = frame.shape[0] // 2, frame.shape[1] // 2
    return frame[y - READABLE_WAVES : y + READABLE_WAVES, x - READABLE_WAVES : x + READABLE_WAVES]


def left_of_waves(frame: np.ndarray) -> float:
    """The share of the source's contrast that is still in the middle of the film."""
    return float(middle(frame).std()) / DRAWN
