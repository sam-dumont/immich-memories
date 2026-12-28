"""The join where a person walks on into the next video: another season, another coat, one step.

Where the shots cut, the person stands at one place and one size in both. The outgoing shot is
brought there before the cut, and the incoming one opens to its whole picture after it. The change
goes from the feet up: over the person and out over the ground they walk on, as far as it ends.

Nothing here is the seed's: the two pictures decide all of it.
"""

from __future__ import annotations

import base64
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from immich_memories.processing.film_light import share_kept
from immich_memories.processing.join_canvas import Canvas, covering, store
from immich_memories.processing.join_drawings import JoinDrawing
from immich_memories.processing.join_motion import between

__all__ = [
    "BRINGS",
    "CARRY_ON_SPAN",
    "CHANGES",
    "OPENS",
    "CarryOn",
    "Walker",
    "laid",
    "packed_outline",
]

# Thirtieths of a second. The outgoing shot is brought to the person's place in so many, ending a
# moment before the cut; the incoming one opens in so many, a little after it.
BRINGS, _BROUGHT_BEFORE = 24, 2
OPENS, _OPENS_AFTER = 40, 9
# So many the join plays before the cut and after it: until both shots are their whole pictures.
CARRY_ON_SPAN = (BRINGS + _BROUGHT_BEFORE, OPENS + _OPENS_AFTER)
# The outgoing shot follows the next one's person from here on.
# Before that nobody sees them move, and their first place is where it is brought.
_FOLLOWS = -10
# The change starts and ends here, seen from the cut.
CHANGES = (-6, 25)
# The ground ends about this many of the person's heights above their feet.
_FAR = 1.45
_OUTLINE_SIDE = 32

# Left, top, right, bottom in pixels.
Box = np.ndarray
# How a picture lies on the screen: how much larger, then how far right and down in pixels.
Lay = tuple[float, float, float]


def packed_outline(inside: np.ndarray) -> str:
    """How sure each spot of the person's box is theirs, small enough to stand in a plan."""
    small = cv2.resize(
        inside.astype(np.float32), (_OUTLINE_SIDE,) * 2, interpolation=cv2.INTER_AREA
    )
    # Sixteen steps are enough: what is made of it is soft.
    steps = np.clip(small * 15 + 0.5, 0, 15).astype(np.uint8)
    return base64.b64encode(zlib.compress(steps.tobytes(), 9)).decode()


def _unpacked(text: str) -> np.ndarray:
    try:
        data = zlib.decompress(base64.b64decode(text))
    except zlib.error as damaged:
        raise ValueError("An outline of a join is damaged") from damaged
    return np.frombuffer(data, np.uint8).reshape(_OUTLINE_SIDE, _OUTLINE_SIDE) / np.float32(15)


@dataclass(frozen=True, slots=True)
class Walker:
    """The person on one of the videos. `boxes` are rows of (when, left, top, right, bottom),
    `outlines` of (when, the outline inside the box); shares of the picture, and thirtieths of a
    second from the cut."""

    when: np.ndarray
    boxes: np.ndarray
    outlined: np.ndarray
    outlines: tuple[np.ndarray, ...]

    @classmethod
    def from_marks(cls, marks: Mapping[str, Any]) -> Walker:
        rows = np.array(marks["boxes"], np.float64)
        outlines = marks["outlines"]
        when, outlined = rows[:, 0], np.array([float(at) for at, _ in outlines])
        if np.any(np.diff(when) <= 0) or np.any(np.diff(outlined) <= 0) or len(outlined) < 2:
            raise ValueError("Somebody who walks on is known at two moments or more, in order")
        return cls(when, rows[:, 1:], outlined, tuple(_unpacked(text) for _, text in outlines))

    def box(self, at: float, size: tuple[int, int]) -> Box:
        sides = [np.interp(at, self.when, side) for side in self.boxes.T]
        return np.array(sides) * (*size, *size)

    def middle(self, at: float, size: tuple[int, int]) -> np.ndarray:
        box = self.box(at, size)
        return (box[:2] + box[2:]) / 2

    def on_the_screen(self, at: float, size: tuple[int, int], lay: Lay, shrink: int) -> np.ndarray:
        """Their outline with the picture laid like this, on a screen so many times smaller."""
        n = int(np.clip(np.searchsorted(self.outlined, at) - 1, 0, len(self.outlined) - 2))
        since, until = self.outlined[n : n + 2]
        share = float(np.clip((at - since) / (until - since), 0, 1))
        inside = self.outlines[n] * (1 - share) + self.outlines[n + 1] * share
        zoom, right, down = lay
        left, top, far, low = self.box(at, size)
        across = (far - left) * zoom / _OUTLINE_SIDE / shrink
        up = (low - top) * zoom / _OUTLINE_SIDE / shrink
        x, y = (left * zoom + right) / shrink, (top * zoom + down) / shrink
        move = np.array([[across, 0, x + across / 2 - 0.5], [0, up, y + up / 2 - 0.5]])
        screen = (size[0] // shrink, size[1] // shrink)
        return cv2.warpAffine(inside, move, screen, flags=cv2.INTER_LINEAR)


def laid(zoom: float, right: float, down: float, size: tuple[int, int]) -> Lay:
    """A picture this much larger, moved so that it still covers the whole screen."""
    width, height = size
    return (
        zoom,
        min(0.0, max(width * (1 - zoom), right)),
        min(0.0, max(height * (1 - zoom), down)),
    )


def _eased(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share**3 * (share * (6 * share - 15) + 10)


class CarryOn(JoinDrawing):
    """`before` and `after` are the person on both videos (`Walker`), `zooms` how much larger each
    is shown at the cut and `spot` where the person's middle then is, in shares of the screen."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._size = canvas.width, canvas.height
        self._old, self._new = (Walker.from_marks(options[one]) for one in ("before", "after"))
        self._zooms = tuple(float(zoom) for zoom in options["zooms"])
        self._spot = np.array(options["spot"], np.float64) * self._size
        if len(self._zooms) != 2 or not all(1 <= zoom <= 2 for zoom in self._zooms):
            raise ValueError("The pictures of a join are never smaller than the screen")
        if self._spot.shape != (2,) or not np.isfinite(self._spot).all():
            raise ValueError("Two people meet at one spot of the screen")
        self._ground = _Ground(canvas)

    def draw(self, before, after, at, out):
        starts, ends = CHANGES
        new = self._incoming(at)
        if at >= ends:
            return self._alone(after, new, out)
        old = self._outgoing(at, new)
        if at <= starts:
            return self._alone(before, old, out)
        self._from_the_feet(before, after, (old, new), at, out)
        return out

    def _incoming(self, at: float) -> Lay:
        zoom, (x, y) = self._zooms[1], self._new.middle(0, self._size)
        opened = _eased((at - _OPENS_AFTER) / OPENS)
        return laid(
            between(zoom, 1, opened),
            between(self._spot[0] - zoom * x, 0, opened),
            between(self._spot[1] - zoom * y, 0, opened),
            self._size,
        )

    def _outgoing(self, at: float, new: Lay) -> Lay:
        """Brought to where the person of the incoming shot is."""
        brought = _eased((at + BRINGS + _BROUGHT_BEFORE) / BRINGS)
        if brought == 0:
            return 1.0, 0.0, 0.0
        zoom, (x, y) = (
            between(1, self._zooms[0], brought),
            self._new.middle(max(at, _FOLLOWS), self._size),
        )
        target = np.array([x * new[0] + new[1], y * new[0] + new[2]])
        place = target - zoom * self._old.middle(at, self._size)
        return laid(
            zoom,
            between(0, place[0], brought),
            between(0, place[1], brought),
            self._size,
        )

    def _alone(self, frame: np.ndarray, lay: Lay, out: np.ndarray) -> np.ndarray:
        if lay == (1.0, 0.0, 0.0):
            return frame
        for plane, target in zip(*map(self.canvas.planes, (frame, out)), strict=True):
            target[:] = self._moved(plane, lay, 0, plane.shape[1])
        return out

    def _moved(self, plane: np.ndarray, lay: Lay, left: int, right: int) -> np.ndarray:
        """Columns `left` to `right` of a plane of the picture laid like this."""
        zoom, across, down = lay
        if zoom == 1 and across == down == 0:
            return plane[:, left:right]
        share = plane.shape[1] / self._size[0], plane.shape[0] / self._size[1]
        # The middles of the pixels stay where they are, whatever a plane's size.
        half = (zoom - 1) / 2
        move = np.array(
            [[zoom, 0, across * share[0] + half - left], [0, zoom, down * share[1] + half]]
        )
        size = (right - left, plane.shape[0])
        moved = cv2.warpAffine(
            plane, move, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        return moved.reshape(plane.shape[0], right - left, *plane.shape[2:])

    def _from_the_feet(self, before, after, lays: tuple[Lay, Lay], at: float, out) -> None:
        planes = [self.canvas.planes(frame) for frame in (before, after, out)]
        new_light = self._moved(planes[1][0], lays[1], 0, planes[1][0].shape[1])
        people = np.maximum(
            *(
                walker.on_the_screen(at, self._size, lay, self._ground.shrink)
                for walker, lay in zip((self._old, self._new), lays, strict=True)
            )
        )
        zoom, across, down = lays[1]
        box = self._new.box(at, self._size) * zoom + (across, down, across, down)
        changed, shade = self._ground.changed(new_light, people, box, at)
        for number, (a, b, target) in enumerate(zip(*planes, strict=True)):
            old = self._moved(a, lays[0], 0, a.shape[1]).astype(np.float32)
            new = new_light if number == 0 else self._moved(b, lays[1], 0, b.shape[1])
            share = covering(changed, a)
            if number == 0:
                # A little shade runs ahead of the change, where the new ground lies on the old.
                black = self.canvas.black(before)[0]
                value, room = old - black, 876 * (64 if self.canvas.semi_planar else 1)
                kept = covering(shade, a)
                old = black + value * share_kept(value / room, kept, self.canvas.transfer)
            store(old + (new.astype(np.float32) - old) * share, target)


class _Ground:
    """When each spot of the screen changes: the feet first, then up the person and out over the
    ground, seen as the flat floor it is, and what is behind the ground last, all in one line."""

    shrink = 2

    def __init__(self, canvas: Canvas) -> None:
        self._scale = canvas.scale
        size = canvas.width // self.shrink, canvas.height // self.shrink
        # In pixels of a frame 1080 on its short side, whatever the film's size.
        x, y = (np.arange(n, dtype=np.float32) for n in size)
        self._x, self._y = (
            (axis * self.shrink + self.shrink / 2) / self._scale for axis in np.meshgrid(x, y)
        )

    def changed(
        self, light: np.ndarray, people: np.ndarray, box: Box, at: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """How much of the new picture each spot shows, and the shade ahead of the change."""
        turn, far = self._turns(light, people, box / self._scale)
        way = (at - CHANGES[0]) / (CHANGES[1] - CHANGES[0])
        reached = -0.10 + 1.42 * way**1.2
        softness = 0.022 + 0.10 * np.clip((far + 60 - self._y) / far, 0, 1)
        share = np.clip((reached - turn) / softness + 0.5, 0, 1)
        ahead = cv2.exp(-np.maximum(turn - reached, 0) / 0.03) * (turn > reached)
        fades = min(1.0, way * 6) * min(1.0, (1 - way) * 5)
        shade = 1 - 0.16 * fades * cv2.GaussianBlur(ahead.astype(np.float32), (0, 0), 1.3)
        return (share * share * (3 - 2 * share)).astype(np.float32), shade.astype(np.float32)

    def _turns(self, light: np.ndarray, people: np.ndarray, box: Box) -> tuple[np.ndarray, float]:
        x, y = self._x, self._y
        left, top, right, feet = box
        middle, tall = (left + right) / 2, feet - top
        far = max(60.0, feet - _FAR * tall)
        away = 1 / np.maximum(y - far, 26)
        here = 1 / max(feet - far, 26)
        ground = np.sqrt(((x - middle) * away) ** 2 + ((away - here) / here * 0.55) ** 2)
        above = np.clip((far + 40 - y) / (far + 40), 0, 1)
        ground = np.minimum(1 - cv2.exp(-ground * 1.05), 0.86) + 0.36 * above
        theirs = cv2.dilate((people > 0.4).astype(np.uint8), np.ones((5, 5)))
        beside = cv2.distanceTransform(1 - theirs, cv2.DIST_L2, 5) * self.shrink / self._scale
        body = 0.02 + 0.20 * np.clip((feet - y) / tall, 0, 1.05) + beside / 260
        # The sooner of the two, without a corner where they meet.
        turn = (
            -cv2.log(cv2.exp(-14 * (ground + 0.03)) + cv2.exp(-14 * body.astype(np.float32))) / 14
        )
        # Bright leaves come a little before the dark between them. Far away the ground turns all
        # at once: there the leaves would decide alone, and it would change in patches.
        near = np.clip((0.80 - turn) / 0.30, 0, 1)
        return turn - 0.075 * self._detail(light) * np.clip(beside / 12, 0, 1) * near, far

    def _detail(self, light: np.ndarray) -> np.ndarray:
        size = (self._x.shape[1], self._x.shape[0])
        small = cv2.resize(light, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        if small.ndim == 3:
            small = small.mean(-1)
        shown = cv2.log((small / max(1.0, float(np.percentile(small, 99.5)))) ** 2 + 0.02)
        around = shown
        for _ in range(3):
            around = cv2.blur(around, (13, 13))
        return np.clip((shown - around) / 1.1, -1, 1)
