"""A shot on its way to its place on a route map, and the next one coming out of its own.

Both are drawn from the film's real frames, so the shot goes on moving, and playing, while it
shrinks, and the next one is already under way when it opens. The map moves under them: where
the place is on the screen is asked anew for every frame.

A size is eased as a zoom, by its logarithm; a straight line would jump at the small end. The
picture's place follows its size, so it grows about its own spot and doesn't slide there first.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from immich_memories.processing.film_light import as_film
from immich_memories.processing.join_canvas import JOIN_RATE, Canvas, covering, in_planes, store
from immich_memories.processing.join_drawings import SmallPicture
from immich_memories.processing.join_motion import between, share_of
from immich_memories.route_map.pace import FLIGHT_SECONDS

__all__ = ["LANDING_SPAN", "TAKE_OFF_SPAN", "Landing", "TakeOff"]

_FLIGHT = FLIGHT_SECONDS * JOIN_RATE
# The landed print goes as the marker sets off.
_PRINT_GOES, _PRINT_GONE = _FLIGHT, _FLIGHT + 15.0
LANDING_SPAN = (0.0, _PRINT_GONE)
TAKE_OFF_SPAN = (_FLIGHT, 0.0)

# Widths of 1080 on the frame's short side: a print after landing, and what a shot takes off as.
_PRINT_WIDTH = {"wide": 170.0, "other": 96.0}
_BORN_WIDTH = 16.0
_EDGE, _EDGE_SHARE = 7.0, 0.045
_SHADOW = 0.76
_CREAM = np.array([248, 240, 226], np.float32) / 255


class _Flight(SmallPicture):
    """`spots` has the place on the map all through the flight, `fps` of them a second, as shares
    of the frame."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._spots: Sequence[tuple[float, float]] = options["spots"]
        if not self._spots:
            raise ValueError("A flight needs its place on the map")
        self._fps = float(options["fps"])
        self._tilt = float(options.get("tilt", 0.0))

    def _spot(self, seconds: float) -> tuple[float, float]:
        """Where the place is that long into the flight, in the frame's units."""
        at = min(max(seconds * self._fps, 0.0), len(self._spots) - 1.0)
        first = int(at)
        x, y = self._spots[first]
        next_x, next_y = self._spots[min(first + 1, len(self._spots) - 1)]
        wide, high = self.canvas.frame_units
        return between(x, next_x, at - first) * wide, between(y, next_y, at - first) * high

    def _fly(
        self,
        ground: np.ndarray,
        shot: np.ndarray,
        out: np.ndarray,
        spot: tuple[float, float],
        opened: float,
        smallest: float,
        share: float = 1.0,
    ) -> None:
        """The shot between its place (`opened` 0) and the whole frame (1), written into `out`."""
        wide, high = self.canvas.frame_units
        width = math.exp(between(math.log(smallest), math.log(wide), opened))
        grown = (width - smallest) / (wide - smallest)
        at = between(spot[0], wide / 2, grown), between(spot[1], high / 2, grown)
        lean = self._tilt * (1 - opened)
        rim = 2 * min(_EDGE, width * _EDGE_SHARE) * math.sqrt(1 - grown)
        shadow = self.shadow((at[0], at[1] + 0.018 * width), width, lean)
        shadow = shadow * (_SHADOW * (1 - grown**3) * share)
        # Rim and picture each bring their own soft edge; a warped edge would streak.
        card = self.card(at, width + rim, lean, 0) * share if rim > 0.3 else None
        picture = self.card(at, width, lean, 0) * share
        cream = in_planes(as_film(_CREAM, self.canvas.transfer), ground, self.canvas)
        shaded = self.canvas.darkened(ground, 1.0, shadow)
        planes = map(self.canvas.planes, (shot, out))
        for shown, light, over, target in zip(shaded, cream, *planes, strict=True):
            if card is not None:
                shown += (light - shown) * covering(card, over)
            small = self.placed(over, at, width / wide, lean)
            shown += (small - shown) * covering(picture, over)
            store(shown, target)


class Landing(_Flight):
    """The shot before the map shrinks to where it was taken, and stays there as a small print."""

    def draw(self, before, after, at, out):
        if at <= 0:
            return before
        share = 1 - _smooth(share_of(at, _PRINT_GOES, _PRINT_GONE))
        if share <= 0:
            return after
        wide, high = self.canvas.frame_units
        smallest = _PRINT_WIDTH["wide" if wide > high else "other"]
        opened = 1 - _eased(share_of(at, 0, _FLIGHT))
        self._fly(after, before, out, self._spot(at / JOIN_RATE), opened, smallest, share)
        return out


class TakeOff(_Flight):
    """The next shot grows out of the marker, and is the whole frame on the cut."""

    def draw(self, before, after, at, out):
        opened = _eased(share_of(at, -_FLIGHT, 0))
        if opened >= 1:
            return after
        self._fly(before, after, out, self._spot((at + _FLIGHT) / JOIN_RATE), opened, _BORN_WIDTH)
        return out


def _eased(share: float) -> float:
    return share * share * share * (share * (6 * share - 15) + 10)


def _smooth(share: float) -> float:
    return share * share * (3 - 2 * share)
