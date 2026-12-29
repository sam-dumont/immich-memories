"""The join through an opening in the picture: an arch, a doorway, a tunnel, a ring.

It gets the opening's outline on the picture itself (`outline`, at least three x, y shares) and
where the film shows both pictures (`places`, see `join_views`). The camera moves in calmly, at a
pace the eye can follow, and the next shot is seen inside from early on. With a horizon in both
pictures (`horizon` and `next_horizon`: how high it is at the left and the right edge of each, as
shares of the picture) the next one's lies where the first one's stood; without, the next picture
is centred. `floor` says that the ground goes on through the opening: it has no edge down there.
`people` is where people are on the first picture, as boxes (left, top, right, bottom). Its view goes
straight over into the next one, so nobody there may be in the opening. The next picture is where the
camera goes, whoever is on it. Both have to fill the frame: the wall and the view are the pictures'
own, and a blurred band is neither. The whole opening has to be on the frame as well.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import cv2
import numpy as np

from immich_memories.processing.join_canvas import (
    Canvas,
    in_light,
    softened,
    store_light,
)
from immich_memories.processing.join_drawings import JoinDrawing
from immich_memories.processing.join_motion import between, share_of, smooth, varied
from immich_memories.processing.join_views import View

__all__ = ["Opening"]

_Point = tuple[float, float]
# The camera moves from here to there, in thirtieths of a second from the cut.
_FROM, _TO = -42.0, 10.0
# How many times nearer the camera gets within a second, where it is fastest. An opening that
# needs more is too small in the picture: a ring in a hand would rush at the viewer.
_FASTEST = 3.1
# The one view is over into the other between these. The wall is still around them.
_FIRST_VIEW, _NEXT_VIEW = -35.0, -14.0
# `smooth` is this much faster in its middle than on average.
_PEAK = 1.5
_MOST_NEAR = _FASTEST ** ((_TO - _FROM) / 30 / _PEAK)

# Points that need up to this much more than the least are as easy to go in through.
_ABOUT_THE_LEAST = 1.05
# A picture this close to the frame's edge reaches it.
_AT_THE_EDGE = 0.004
# How much of a person's box shows in the opening before they count as seen there.
_SEEN = 0.12


class Opening(JoinDrawing):
    """The camera walks through an opening. What is outside hardly grows, the walls pass by."""

    _MOST_CROPPED = 1.7

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        vary = varied(options.get("seed"))
        self._second = options["places"][1]
        if not all(_fills(place(at)) for place in options["places"] for at in (_FROM, 0.0, 32.0)):
            raise ValueError("A picture leaves a band beside it")
        # Held from its first frame: a wall that moved on its own would not pass by as one.
        self._rests: View = options["places"][0](_FROM)
        self._mask = self._drawn_outline(options["outline"])
        self._horizon = self._found_horizon(options)
        self._into, needs = _easiest(self._mask, self._horizon)
        if needs > _MOST_NEAR:
            raise ValueError("The opening is too small for a calm move")
        # A little further, so that its soft edge is gone too.
        self._closest = 1.06 * needs
        self._late = vary(2)
        self._sides: tuple[np.ndarray, np.ndarray] | None = None
        if self._taking_over(0.0)[0] > self._MOST_CROPPED:
            raise ValueError("The two horizons are too far apart")
        if self._somebody_inside():
            raise ValueError("Somebody would vanish from the opening")

    def _drawn_outline(self, outline: Any) -> np.ndarray:
        """How much of each pixel is inside, where the photo is held."""
        corners = np.array(outline, np.float64)
        if corners.ndim != 2 or corners.shape[1] != 2 or len(corners) < 3:
            raise ValueError("An outline needs three points or more")
        size = (self.canvas.width, self.canvas.height)
        corners = self._rests.onto(corners, size)
        shares = corners / size
        if shares.min() < -_AT_THE_EDGE or shares.max() > 1 + _AT_THE_EDGE:
            raise ValueError("The frame cuts the opening off")
        # Pixel centres are whole numbers for OpenCV, which takes sixteenths of them.
        corners = np.round((corners - 0.5) * 16).astype(np.int32)
        inside = np.zeros((size[1], size[0]), np.uint8)
        cv2.fillPoly(inside, [corners], 255, cv2.LINE_AA, shift=4)
        drawn = cv2.GaussianBlur(inside.astype(np.float32) / 255, (0, 0), 2.5 * self.canvas.scale)
        return drawn * self._on_the_floor(drawn) if self.options.get("floor") else drawn

    def _on_the_floor(self, drawn: np.ndarray) -> np.ndarray:
        """The ground inside turns into the next picture's little by little, row by row."""
        rows = np.flatnonzero((drawn > 0.5).any(axis=1))
        if not len(rows):
            return np.ones(1, np.float32)
        end, over = rows[-1], 0.16 * (rows[-1] - rows[0] + 1)
        share = np.clip((end - np.arange(len(drawn), dtype=np.float32)) / over, 0, 1)
        return (share * share * (3 - 2 * share))[:, None]

    def _found_horizon(self, options: Mapping[str, Any]) -> tuple[float, float] | None:
        """The first picture's on the frame, where both pictures have one."""
        if options.get("horizon") is None or options.get("next_horizon") is None:
            return None
        return _level(self._rests, options["horizon"], self.canvas)

    def _gone(self, at: float) -> float:
        """How far the camera is on its way, from 0 to 1."""
        return smooth(share_of(at + self._late, _FROM + 2, _TO))

    def draw(self, before, after, at, out):
        if at <= -44 or at >= 32:
            return before if at < 0 else after
        if self._sides is None:
            walls = in_light(before, self.canvas)
            self._sides = walls, _continued(walls, self._mask, self.canvas.scale)
        walls, outside = self._sides
        shown = self._outside_at(outside, after, at)
        if self._gone(at) < 1:
            shown = self._behind_walls(walls, shown, at)
        store_light(shown, out, self.canvas)
        return out

    def _outside_at(self, outside: np.ndarray, after: np.ndarray, at: float) -> np.ndarray:
        """What is seen through the opening: the first picture's view, then the next picture, each
        in its own light."""
        over = smooth(share_of(at, _FIRST_VIEW, _NEXT_VIEW))
        shown = np.zeros((), np.float32)
        if over < 1:
            shown = nearer(outside, 1 + 0.1 * self._gone(at), self._into) * (1 - over)
        if over > 0:
            size = (self.canvas.width, self.canvas.height)
            move = _placed(*self._taking_over(at))
            following = in_light(after, self.canvas)
            following = cv2.warpAffine(following, move, size, borderMode=cv2.BORDER_REPLICATE)
            shown = shown + following * over
        return shown

    def _somebody_inside(self) -> bool:
        """Whether a person on the first picture is seen in the opening."""
        size = (self.canvas.width, self.canvas.height)
        for left, top, right, bottom in self.options.get("people") or ():
            ends = self._rests.onto(np.array([[left, top], [right, bottom]]), size)
            (x0, y0), (x1, y1) = np.clip(np.round(ends), 0, size).astype(int)
            whole = max(float(np.prod(np.abs(ends[1] - ends[0]))), 1.0)
            if float(self._mask[y0:y1, x0:x1].sum()) > _SEEN * whole:
                return True
        return False

    def _behind_walls(self, walls: np.ndarray, outside: np.ndarray, at: float) -> np.ndarray:
        near = self._closest ** self._gone(at)
        seen = nearer(self._mask, near, self._into, cv2.INTER_CUBIC)
        # The floor stays as soft as it is.
        seen = np.clip(seen, 0, 1) if self.options.get("floor") else _hardened(seen, near)
        seen = seen[..., None]
        return nearer(walls, near, self._into) * (1 - seen) + outside * seen

    def _taking_over(self, at: float) -> tuple[float, float, _Point, _Point]:
        """How the next picture is placed in the opening, then as the film frames it: its size,
        its turn, and which point of it goes where."""
        settled = smooth(share_of(at, -12, 32))
        size, frame = 1 + 0.06 * (1 - settled), (self.canvas.width, self.canvas.height)
        x, y = frame[0] / 2, frame[1] / 2
        if self._horizon is None:
            # As much of the way to the opening's middle as the picture reaches.
            room = 0.12 * (1 - settled)
            aside = [
                float(np.clip(there - here, -room * here, room * here))
                for there, here in zip(self._into, (x, y), strict=True)
            ]
            source, target, turn = (x, y), (x + aside[0], y + aside[1]), 0.0
        else:
            stood, tilted = self._horizon
            middle, tilt = _level(self._second(at), self.options["next_horizon"], self.canvas)
            source, target = (x, middle), (x, between(stood, middle, settled))
            turn = between(math.atan(tilt) - math.atan(tilted), 0, settled)
        return size * _covering(frame, source, target, turn), turn, source, target


def _easiest(
    mask: np.ndarray, horizon: tuple[float, float] | None
) -> tuple[tuple[float, float], float]:
    """Where the camera goes in, and how many times nearer it gets until only the inside is left.

    On the horizon where there is one: walked towards, it stays where it is.
    """
    shrink = 160 / max(mask.shape)
    size = (round(mask.shape[1] * shrink), round(mask.shape[0] * shrink))
    inside = cv2.resize(mask, size, interpolation=cv2.INTER_AREA) > 0.5
    rows, columns = np.nonzero(inside)
    if not len(rows):
        raise ValueError("The outline is not on the frame")
    if horizon is not None:
        level, tilt = horizon
        line = (level + tilt * ((columns + 0.5) / shrink - mask.shape[1] / 2)) * shrink
        on_it = np.abs(rows + 0.5 - line) <= 0.5
        rows, columns = rows[on_it], columns[on_it]
        if not len(rows):
            raise ValueError("The horizon is not in the opening")
    step = max(1, len(rows) // 150)
    needs = [_zoom_out_of(inside, x, y) for x, y in zip(columns[::step], rows[::step], strict=True)]
    # The middle of all that need about the least: with a flat sill in the way that is nearly every
    # point, and a hair's difference in the outline would choose between the edges.
    good = np.flatnonzero(np.array(needs) <= _ABOUT_THE_LEAST * min(needs))
    spots = np.c_[columns[::step], rows[::step]][good]
    best = int(good[np.argmin(np.linalg.norm(spots - spots.mean(axis=0), axis=1))])
    column, row = columns[::step][best] + 0.5, rows[::step][best] + 0.5
    return (float(column / shrink), float(row / shrink)), needs[best]


def _zoom_out_of(inside: np.ndarray, x: int, y: int) -> float:
    """How many times nearer to this point the walls leave the frame on every side."""
    height, width = inside.shape
    turns = np.linspace(0, 2 * math.pi, 72, endpoint=False)
    far = np.arange(math.ceil(math.hypot(width, height)))
    across = np.round(x + np.outer(np.cos(turns), far)).astype(int)
    down = np.round(y + np.outer(np.sin(turns), far)).astype(int)
    on_frame = (across >= 0) & (across < width) & (down >= 0) & (down < height)
    open_there = inside[down.clip(0, height - 1), across.clip(0, width - 1)] | ~on_frame
    walls = np.where(open_there.all(axis=1), np.inf, open_there.argmin(axis=1))
    return float(np.max(np.maximum(1, on_frame.sum(axis=1) / np.maximum(walls, 1))))


def _level(view: View, horizon: Any, canvas: Canvas) -> tuple[float, float]:
    """A horizon on the frame: how high it is in the middle, and how much it falls to the right."""
    left, right = (float(at) for at in horizon)
    ends = view.onto(np.array([[0.0, left], [1.0, right]]), (canvas.width, canvas.height))
    tilt = (ends[1, 1] - ends[0, 1]) / (ends[1, 0] - ends[0, 0])
    return float(ends[0, 1] + tilt * (canvas.width / 2 - ends[0, 0])), float(tilt)


def _placed(size: float, turn: float, source: _Point, target: _Point) -> np.ndarray:
    cos, sin = size * math.cos(turn), size * math.sin(turn)
    x, y = source
    return np.array(
        [
            [cos, sin, target[0] - cos * x - sin * y],
            [-sin, cos, target[1] + sin * x - cos * y],
        ]
    )


def _covering(frame: tuple[int, int], source: _Point, target: _Point, turn: float) -> float:
    """The least a picture must grow to still fill the frame once moved and turned so."""
    cos, sin = math.cos(turn), math.sin(turn)
    least = 1.0
    for corner in ((0, 0), (frame[0], 0), (0, frame[1]), frame):
        x, y = corner[0] - target[0], corner[1] - target[1]
        # The corner as the picture has it, from its own fixed point.
        for reach, low, high in (
            (cos * x - sin * y, source[0], frame[0] - source[0]),
            (sin * x + cos * y, source[1], frame[1] - source[1]),
        ):
            room = high if reach > 0 else low
            if room <= 0:
                return math.inf
            least = max(least, abs(reach) / room)
    return least


def _continued(picture: np.ndarray, mask: np.ndarray, scale: float) -> np.ndarray:
    """What is seen through an opening, carried on behind the walls around it."""
    # WHY from well inside: at its edge the picture already has some of the wall in it, and that
    # line would stay on the screen once the wall is gone.
    depth = _depths(mask) / scale
    inner = depth > 14
    across_it = inner.sum(axis=1)
    # The tip of an arch is a few pixels wide: carried on, it would be a stripe.
    rows = np.flatnonzero(across_it > 0.5 * across_it.max())
    if not len(rows) or not across_it.max():
        raise ValueError("Nothing is seen through the opening")
    height, width = mask.shape
    left = inner.argmax(axis=1)
    right = width - 1 - inner[:, ::-1].argmax(axis=1)
    down = np.clip(np.arange(height), rows[0], rows[-1])
    across = np.clip(np.arange(width)[None], left[down][:, None], right[down][:, None])
    soft = softened(picture[down[:, None], across], 22 * scale)
    seen = np.clip((depth - 14) / 26, 0, 1).astype(np.float32)[..., None]
    return picture * seen + soft * (1 - seen)


def _hardened(mask: np.ndarray, near: float, by: float = 0.4) -> np.ndarray:
    """An outline seen from closer is no softer."""
    return np.clip((mask - 0.5) * np.float32(1 + (near - 1) * by) + 0.5, 0, 1)


def _depths(mask: np.ndarray) -> np.ndarray:
    """How far each point inside an outline is from its edge."""
    inside = cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0) > 0.6
    return cv2.distanceTransform(inside.astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]


def nearer(
    plane: np.ndarray, zoom: float, into: tuple[float, float], how: int = cv2.INTER_LINEAR
) -> np.ndarray:
    """The plane as the camera sees it closer to one point, which stays where it is."""
    move = np.array([[zoom, 0, into[0] * (1 - zoom)], [0, zoom, into[1] * (1 - zoom)]], np.float32)
    size = (plane.shape[1], plane.shape[0])
    return cv2.warpAffine(plane, move, size, flags=how, borderMode=cv2.BORDER_REPLICATE)


def _fills(view: View) -> bool:
    return (
        max(view.left, view.top) <= _AT_THE_EDGE
        and min(view.left + view.width, view.top + view.height) >= 1 - _AT_THE_EDGE
    )
