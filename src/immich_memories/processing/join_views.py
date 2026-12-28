"""Where a point of a picture is on the film's frame while a join plays.

What a join was found by (an outline, a horizon, something passing the lens) is known on the
picture itself, as shares of it. The film shows that picture whole beside a blur or cropped, and
a photo moves. So the place on the frame is asked for each frame of the join.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from immich_memories.processing.join_canvas import JOIN_RATE

__all__ = ["FittedPicture", "PicturePlace", "ShotView", "View", "ViewAt"]


@dataclass(frozen=True, slots=True)
class View:
    """A picture on the frame, in shares of the frame: its left, top, width and height there."""

    left: float
    top: float
    width: float
    height: float

    def onto(self, points: np.ndarray, frame: tuple[int, int]) -> np.ndarray:
        """Points of the picture (x, y shares) as pixels of a frame of this size."""
        shares = np.asarray(points, np.float64)
        return (shares * (self.width, self.height) + (self.left, self.top)) * frame


# Where a shot's picture is, by the join's own time: thirtieths of a second from the cut.
ViewAt = Callable[[float], View]


class PicturePlace(Protocol):
    """Where a clip's file shows its picture."""

    def at(self, seconds: float) -> View:
        """The view this far into the clip's file."""
        ...


@dataclass(frozen=True, slots=True)
class FittedPicture:
    """A video, shown whole in the middle of the frame."""

    aspect: float
    frame: float

    def at(self, _seconds: float) -> View:
        wide = min(1.0, self.aspect / self.frame)
        high = min(1.0, self.frame / self.aspect)
        return View((1 - wide) / 2, (1 - high) / 2, wide, high)


@dataclass(frozen=True, slots=True)
class ShotView:
    """One shot of a join: its picture's place, and where in its file the cut is."""

    place: PicturePlace
    cut_seconds: float

    def __call__(self, at: float) -> View:
        return self.place.at(self.cut_seconds + at / JOIN_RATE)
