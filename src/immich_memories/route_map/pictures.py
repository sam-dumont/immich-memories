"""Pictures that were taken on the way, shown on the map where the marker waits for them.

One grows out of the place it was taken at, stands beside it long enough to be looked at, whole and
still, and goes back before the marker sets off again.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

from immich_memories.processing.picture_mix import RGB_WHITE
from immich_memories.route_map.journey import Photo, eased
from immich_memories.route_map.pace import PICTURE_GROWS_SECONDS, WAIT_SECONDS
from immich_memories.titles.map_pins import Box
from immich_memories.tracks.line import Floats

__all__ = ["Print"]

# In shares of the frame's short side, as the side of a square as large as the picture: people on a
# smaller one are too small. And in pixels of a frame 1080 on its short side, what it keeps free.
_SIZES = (0.75, 0.68, 0.61, 0.54)
_EDGE, _FREE = 40.0, 26.0
_TRIED = 15
_BORN = 16.0
_RIM, _RIM_SHARE = 7.0, 0.045
_CREAM = (248, 240, 226)
_SHADOW = 0.42
_LEANS = (0.8, 2.6)


@dataclass(frozen=True)
class Print:
    """A picture on a map that stands still: where it stands, and from when."""

    pixels: Photo = field(repr=False)
    since: float
    # Where it was taken, and the middle of where it stands, on the frame.
    spot: tuple[float, float]
    at: tuple[float, float]
    lean: float
    rim: float

    @classmethod
    def beside(
        cls,
        picture: Photo,
        since: float,
        spot: tuple[float, float],
        size: tuple[int, int],
        *,
        way: Floats,
        keeps_off: Sequence[Box],
        seed: str,
    ) -> Print | None:
        """The picture where there is room for it, as large as that allows; None without.

        It never lies on what it `keeps_off`: the marker and the words. Of the `way` so far it
        covers as little as it can."""
        rows, columns = picture.shape[:2]
        aspect, unit = columns / rows, min(size) / 1080
        rng = random.Random(f"{seed}|picture")
        lean = rng.choice((-1, 1)) * rng.uniform(*_LEANS)
        for share in _SIZES:
            wide = share * min(size) * math.sqrt(aspect)
            high = wide / aspect
            half = _half(wide + 2 * _RIM * unit, high + 2 * _RIM * unit, lean)
            at = _best_place(half, size, unit, spot, way, keeps_off)
            if at is not None:
                shown = (round(wide), round(high))
                pixels = cv2.resize(picture, shown, interpolation=cv2.INTER_AREA)
                return cls(np.asarray(pixels, picture.dtype), since, spot, at, lean, _RIM * unit)
        return None

    def draw(self, frame: Photo, seconds: float) -> None:
        """Lay it on the frame of that second, into the frame itself."""
        into, left = seconds - self.since, self.since + WAIT_SECONDS - seconds
        if into <= 0 or left <= 0:
            return
        opened = float(eased(np.array(min(into, left) / PICTURE_GROWS_SECONDS)))
        rows, columns = self.pixels.shape[:2]
        # A size grows by its logarithm, and the place goes with the size.
        wide = math.exp(math.log(_BORN) + opened * (math.log(columns) - math.log(_BORN)))
        size, grown = wide / columns, (wide - _BORN) / (columns - _BORN)
        at = tuple(a + (b - a) * grown for a, b in zip(self.spot, self.at, strict=True))
        rim = min(self.rim, wide * _RIM_SHARE)
        _lay(frame, self.pixels, at, size, self.lean * grown, rim)


def _half(wide: float, high: float, lean: float) -> tuple[float, float]:
    """Half of what a leaning picture takes, across and down."""
    turn = math.radians(abs(lean))
    return (
        (wide * math.cos(turn) + high * math.sin(turn)) / 2,
        (high * math.cos(turn) + wide * math.sin(turn)) / 2,
    )


def _best_place(
    half: tuple[float, float],
    size: tuple[int, int],
    unit: float,
    spot: tuple[float, float],
    way: Floats,
    keeps_off: Sequence[Box],
) -> tuple[float, float] | None:
    edge, free = _EDGE * unit, _FREE * unit
    room = [side - 2 * (edge + need) for side, need in zip(size, half, strict=True)]
    if min(room) < 0:
        return None
    places = []
    for x in np.linspace(edge + half[0], size[0] - edge - half[0], _TRIED).tolist():
        for y in np.linspace(edge + half[1], size[1] - edge - half[1], _TRIED).tolist():
            box = Box(x - half[0], y - half[1], x + half[0], y + half[1])
            if any(_meet(box, other, free) for other in keeps_off):
                continue
            covered = round(_inside(way, box, free) / max(len(way), 1), 2)
            places.append((covered, math.hypot(x - spot[0], y - spot[1]), x, y))
    return min(places)[2:] if places else None


def _inside(at: Floats, box: Box, free: float) -> int:
    x, y = at.T
    across = (x > box.left - free) & (x < box.right + free)
    return int((across & (y > box.top - free) & (y < box.bottom + free)).sum())


def _meet(one: Box, other: Box, free: float) -> bool:
    return (
        one.left - free < other.right
        and other.left < one.right + free
        and one.top - free < other.bottom
        and other.top < one.bottom + free
    )


def _lay(
    frame: Photo,
    pixels: Photo,
    at: tuple[float, ...],
    size: float,
    lean: float,
    rim: float,
) -> None:
    """A picture with a light rim and a soft shadow, `size` times as large and leaning."""
    # From a copy about as large as it is shown, or fine detail shimmers while it grows.
    small, whole = pixels, pixels.shape[1] * size
    while whole < 0.5 * small.shape[1] and min(small.shape[:2]) > 4:
        halved = cv2.resize(small, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        small = np.asarray(halved, pixels.dtype)
    size = whole / small.shape[1]
    rows, columns = small.shape[:2]
    half = _half(columns * size + 2 * rim, rows * size + 2 * rim, lean)
    soft = 0.022 * columns * size
    reach = [int(side + 3 * soft + 3) for side in half]
    left, top = max(0, int(at[0]) - reach[0]), max(0, int(at[1]) - reach[1])
    right = min(frame.shape[1], int(at[0]) + reach[0])
    bottom = min(frame.shape[0], int(at[1]) + reach[1])
    if right <= left or bottom <= top:
        return
    part = frame[top:bottom, left:right].astype(np.float32)
    middle = at[0] - left, at[1] - top
    shape = part.shape[:2]
    shadow = _cover(shape, (middle[0], middle[1] + soft), columns * size, rows * size, lean, rim)
    if soft > 0.5:
        shadow = np.asarray(cv2.GaussianBlur(shadow, (0, 0), soft), np.float32)
    part *= 1 - _SHADOW * shadow[..., None]
    card = _cover(shape, middle, columns * size, rows * size, lean, rim)[..., None]
    white = RGB_WHITE if frame.dtype == np.int16 else 255
    part += (np.array(_CREAM, np.float32) * (white / 255) - part) * card
    turn = math.radians(lean)
    cos, sin = size * math.cos(turn), size * math.sin(turn)
    way = np.array([[cos, -sin, 0.0], [sin, cos, 0.0]])
    way[:, 2] = np.array(middle) - 0.5 - way[:, :2] @ [(columns - 1) / 2, (rows - 1) / 2]
    drawn = cv2.warpAffine(small, way, shape[::-1], borderMode=cv2.BORDER_REPLICATE)
    covers = _cover(shape, middle, columns * size, rows * size, lean, 0.0)[..., None]
    part += (drawn.astype(np.float32) - part) * covers
    # An HDR print can be brighter than the paper and outside the map's colour gamut.
    frame[top:bottom, left:right] = np.floor(part + 0.5)


def _cover(
    shape: tuple[int, ...],
    middle: tuple[float, float],
    wide: float,
    high: float,
    lean: float,
    rim: float,
) -> Floats:
    """How much of each pixel a leaning rectangle covers."""
    turn = math.radians(lean)
    across = np.arange(shape[1], dtype=np.float32) + 0.5 - middle[0]
    down = np.arange(shape[0], dtype=np.float32)[:, None] + 0.5 - middle[1]
    along = np.abs(across * math.cos(turn) + down * math.sin(turn))
    over = np.abs(down * math.cos(turn) - across * math.sin(turn))
    inside = np.minimum(wide / 2 + rim - along, high / 2 + rim - over)
    return np.clip(inside + 0.5, 0, 1).astype(np.float32)
