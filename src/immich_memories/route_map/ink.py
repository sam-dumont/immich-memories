"""Colour laid straight onto a frame through a mask, and the words of a map."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from immich_memories.titles.font_chain import title_font
from immich_memories.titles.fonts import FontWeight, bundled_font_path
from immich_memories.titles.map_colours import Colour

__all__ = [
    "Pixels",
    "Shares",
    "Text",
    "lay",
    "rim_of",
]

Pixels = NDArray[np.uint8]
# How much of a colour each pixel gets, from 0 to 1.
Shares = NDArray[np.float32]


def lay(
    frame: Pixels, mask: Shares, colour: Colour, at: tuple[int, int] = (0, 0), share: float = 1.0
) -> None:
    """Colour the frame through a mask whose top left corner is at the pixel `at`."""
    left, top = at
    x0, y0 = max(0, left), max(0, top)
    x1 = min(frame.shape[1], left + mask.shape[1])
    y1 = min(frame.shape[0], top + mask.shape[0])
    if x1 <= x0 or y1 <= y0 or share <= 0:
        return
    # A mark covers a little of the box around it: only its own pixels are touched.
    part = mask[y0 - top : y1 - top, x0 - left : x1 - left]
    rows, columns = np.nonzero(part > 0.002)
    cover = part[rows, columns, None] * np.float32(share)
    under = frame[rows + y0, columns + x0].astype(np.float32)
    drawn = under + (np.array(colour, np.float32) - under) * cover + 0.5
    frame[rows + y0, columns + x0] = drawn.astype(np.uint8)


class Text(NamedTuple):
    """Words with the top left corner of their letters, their size in pixels and their weight."""

    words: str
    at: tuple[float, float]
    size: int
    weight: FontWeight = "SemiBold"

    @property
    def wide(self) -> float:
        return _letters(self.words, self.size, self.weight)[2]

    @property
    def box(self) -> tuple[int, int, int, int]:
        """What its letters cover on the frame: left, top, right, bottom."""
        _, _, wide, top, bottom = _letters(self.words, self.size, self.weight)
        left, high = self.at
        return round(left), round(high + top), round(left + wide), round(high + bottom)

    def onto(self, letters: Shares, rims: Shares, share: float = 1.0) -> None:
        """Add the letters, and the fine rim around them, to two masks as large as the frame."""
        if share <= 0 or not self.words:
            return
        mask, rim, *_ = _letters(self.words, self.size, self.weight)
        room = self.size // 2 + 1
        left, top = round(self.at[0]) - room, round(self.at[1]) - room
        for one, over in ((mask, letters), (rim, rims)):
            x0, y0 = max(0, left), max(0, top)
            x1 = min(over.shape[1], left + one.shape[1])
            y1 = min(over.shape[0], top + one.shape[0])
            if x1 > x0 and y1 > y0:
                part = one[y0 - top : y1 - top, x0 - left : x1 - left] * np.float32(share)
                np.maximum(over[y0:y1, x0:x1], part, out=over[y0:y1, x0:x1])


def rim_of(size: int) -> int:
    """The pixels of rim around letters of a size: enough to part them from any ground, too
    little to be a ground of its own."""
    return max(1, round(1 + size * 0.04))


@lru_cache(maxsize=256)
def _letters(
    words: str, size: int, weight: FontWeight
) -> tuple[Shares, Shares, float, float, float]:
    path = bundled_font_path("Outfit", weight)
    if path is None:
        raise FileNotFoundError("The font of the maps is missing")
    font = title_font(path, size)
    room = size // 2 + 1
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), words, font=font)
    shape = math.ceil(box[2]) + 2 * room, math.ceil(box[3]) + 2 * room
    letters, rim = Image.new("L", shape), Image.new("L", shape)
    ImageDraw.Draw(letters).text((room, room), words, font=font, fill=255)
    ImageDraw.Draw(rim).text((room, room), words, font=font, fill=255, stroke_width=rim_of(size))
    masks = [np.asarray(canvas, np.float32) / np.float32(255) for canvas in (letters, rim)]
    return masks[0], masks[1], float(box[2]), float(box[1]), float(box[3])
