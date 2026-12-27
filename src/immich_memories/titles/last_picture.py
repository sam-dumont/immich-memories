"""The last picture of a film over its own pictures: sharp first, then out of focus and darker.

It works on frames as they are decoded, in the film's own layout, so nothing is converted and
the first of them follows the last clip unchanged.
"""

from __future__ import annotations

import numpy as np

from immich_memories.ending_timing import out_of_focus
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.soft_focus import soft_and_dark

__all__ = ["LastPicture"]

# At its softest, as a share of the short side, and how the blur gets there.
_SOFTEST, _GROWS = 60 / 1080, 1.5
# How much of its light the picture has lost by then, on a screen's own scale.
_DIMS = 0.25


class LastPicture:
    """Draws the frames of the ending of one film."""

    def __init__(self, width: int, height: int, transfer: HdrTransfer) -> None:
        self._size = (width, height)
        self._transfer = None if transfer is HdrTransfer.NONE else transfer.value

    def draw(self, frame: np.ndarray, progress: float) -> np.ndarray:
        """A flat 4:2:0 frame `progress` (0 to 1) into the ending. Sharp, it is the frame itself."""
        way = out_of_focus(progress)
        if way <= 0:
            return frame
        out = np.empty_like(frame)
        soft_and_dark(frame, out, self._size, _SOFTEST * way**_GROWS, _DIMS * way, self._transfer)
        return out
