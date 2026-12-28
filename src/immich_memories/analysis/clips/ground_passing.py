"""How the ground goes by under somebody, as they walk over it.

On the picture everything moves with the camera. Against their own body only the ground does, and
only when they go somewhere: it comes towards somebody seen from behind, goes away from somebody
who comes along, passes sideways under somebody seen from the side, and stays where it is under
somebody who stands there, however the camera moves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

import cv2
import numpy as np

__all__ = ["GROUND_RATE", "GroundPassing", "ground_passing", "walk_the_same_way"]

# Pictures a second. At fewer a road goes by too far from one to the next to know a spot again.
GROUND_RATE = 30.0
# From here down on their body what is around it is ground: a share of their height.
_KNEES = 0.6
# Spots that have to be known again, and how far off, in pixels, one may be after going there and
# back: on plain ground nothing is known again, and that is no movement of zero.
_SPOTS, _THERE_AND_BACK = 4, 0.7
_WINDOW, _LEVELS = (15, 15), 4
# Pictures before a cut, or after it, that say how it goes by, and of those how many have to know.
_AROUND, _KNOWN = 32, 10
# Somebody walks from here on, in heights of their body a second.
_WALKS = 0.3
# How alike the ground has to go by under both: 1 is the same way, 0 a right angle, -1 back.
_SAME_WAY = 0.79


@dataclass(frozen=True, slots=True, eq=False)
class GroundPassing:
    """`steps` is what `ground_passing` gives for a stretch of video, `GROUND_RATE` a second."""

    steps: np.ndarray

    def until(self, second: float) -> np.ndarray | None:
        """How it goes by up to this second of the stretch; None where that can't be told."""
        end = round(second * GROUND_RATE)
        return self._usual(end - _AROUND, end)

    def since(self, second: float) -> np.ndarray | None:
        start = round(second * GROUND_RATE)
        return self._usual(start, start + _AROUND)

    def _usual(self, first: int, last: int) -> np.ndarray | None:
        known = self.steps[max(0, first) : max(0, last)]
        known = known[np.isfinite(known).all(1)].astype(np.float64)
        return np.median(known, axis=0) if len(known) >= _KNOWN else None


def walk_the_same_way(one: np.ndarray | None, other: np.ndarray | None) -> bool:
    """Whether the ground goes by under both of them, and the same way. What can't be told isn't."""
    if one is None or other is None:
        return False
    paces = float(np.linalg.norm(one)), float(np.linalg.norm(other))
    return bool(min(paces) >= _WALKS and one @ other >= _SAME_WAY * paces[0] * paces[1])


def ground_passing(frames: Sequence[np.ndarray] | np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """From each picture to the next, how the ground moves under them, right and down, in heights
    of their body a second: (pictures - 1, 2), not a number where that can't be seen. `boxes` has
    left, top, right, bottom in shares of the picture, not a number where nobody is."""
    grey = [cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) for frame in frames]
    found = np.full((max(0, len(grey) - 1), 2), np.nan)
    for n, (one, other) in enumerate(pairwise(grey)):
        if np.isfinite(boxes[n : n + 2]).all():
            sides = np.tile(one.shape[::-1], 2)
            found[n] = _under(one, other, boxes[n] * sides, boxes[n + 1] * sides)
    return found * GROUND_RATE


def _under(one: np.ndarray, other: np.ndarray, box: np.ndarray, next_box: np.ndarray) -> np.ndarray:
    left, top, right, bottom = box
    high = bottom - top
    ground = np.zeros(one.shape, np.uint8)
    ground[max(0, round(top + _KNEES * high)) :] = 255
    ground[: round(bottom + 4), max(0, round(left - 8)) : max(0, round(right + 8))] = 0
    spots = cv2.goodFeaturesToTrack(one, 200, 0.02, 5, mask=ground)
    if spots is None:
        return np.full(2, np.nan)
    there, seen = _found_again(one, other, spots)
    back, again = _found_again(other, one, there)
    apart = np.linalg.norm((spots - back).reshape(-1, 2), axis=1)
    known = (seen.ravel() > 0) & (again.ravel() > 0) & (apart < _THERE_AND_BACK)
    if known.sum() < _SPOTS:
        return np.full(2, np.nan)
    start, end = spots.reshape(-1, 2)[known], there.reshape(-1, 2)[known]
    # Where each spot would be if it went along with them.
    along = _feet(next_box) + (start - _feet(box)) * (next_box[3] - next_box[1]) / high
    return np.median(end - along, axis=0) / high


def _found_again(
    one: np.ndarray, other: np.ndarray, spots: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    there, seen, _ = cv2.calcOpticalFlowPyrLK(
        one, other, spots, np.empty_like(spots), winSize=_WINDOW, maxLevel=_LEVELS
    )
    return there, seen


def _feet(box: np.ndarray) -> np.ndarray:
    return np.array([(box[0] + box[2]) / 2, box[3]])
