"""The last picture of a film over its own pictures: sharp first, then out of focus and darker.

It works on frames as they are decoded, in the film's own layout, so the first of them follows the
last clip unchanged. In an HDR film they lose their light and focus in ordinary video's values.
"""

from __future__ import annotations

import numpy as np

from immich_memories.ending_timing import out_of_focus
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.join_canvas import JOIN_RATE, Canvas
from immich_memories.processing.picture_mix import ordinary_values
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
        film = None if transfer is HdrTransfer.NONE else transfer.value
        self._space = ordinary_values(Canvas(width, height, JOIN_RATE, transfer=film))

    def draw(self, frame: np.ndarray, progress: float) -> np.ndarray:
        """A flat 4:2:0 frame `progress` (0 to 1) into the ending. Sharp, it is the frame itself."""
        way = out_of_focus(progress)
        if way <= 0:
            return frame
        space, out = self._space, np.empty_like(frame)
        shot = frame if space is None else space.there(frame)
        drawn = out if space is None else np.empty_like(shot)
        soft_and_dark(shot, drawn, self._size, _SOFTEST * way**_GROWS, _DIMS * way, None)
        if space is not None:
            space.back(drawn, out)
        return out
