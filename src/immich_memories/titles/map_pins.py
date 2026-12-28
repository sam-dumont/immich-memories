"""The pins of a satellite map and their names, each where there is room for it."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from immich_memories.route_map.ink import Pixels, lay, rim_of
from immich_memories.route_map.marks import place

from .font_chain import title_font
from .fonts import bundled_font_path
from .map_colours import MapInk

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont

PIN_LABEL_SHARE = 0.034
# Font floor as a fraction of frame width: 10px at a 1080-wide frame, so a 4K render does not
# stop shrinking at a 1080p-sized minimum.
MIN_PIN_LABEL_RATIO = 10 / 1080


class Box(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Pin:
    """A place with an optional name."""

    lat: float = field(repr=False)
    lon: float = field(repr=False)
    name: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class PinSpot:
    """A pin on a frame: its middle, its name and the name's corner."""

    at: tuple[float, float]
    unit: float
    name: str | None = field(repr=False)
    corner: tuple[float, float]
    font: Font | None
    box: Box
    letters: Box = Box(0, 0, 0, 0)


@lru_cache(maxsize=256)
def cached_pin_label_font(
    name: str, base_size: int, max_width: int, min_size: int
) -> tuple[Font, int]:
    """The largest font a name fits its width in, in the letters of the maps' other words."""
    path = bundled_font_path("Outfit", "SemiBold")
    if path is None:
        raise FileNotFoundError("The font of the maps is missing")
    size = base_size
    while True:
        font = title_font(path, size)
        left, _, right, _ = font.getbbox(name)
        if right - left <= max_width or size <= min_size:
            return font, math.ceil(right - left)
        size -= 1


def spot_of(pin: Pin, at: tuple[float, float], size: tuple[int, int]) -> PinSpot | None:
    """Where a pin and the name over it stand on a frame this large, None when it is out of sight."""
    w, h = size
    (sx, sy), unit = at, min(w, h) / 1080
    ring = round(15 * unit)
    margin = ring * 3
    if sx < -margin or sx > w + margin or sy < -margin or sy > h + margin:
        return None
    box = Box(sx - ring, sy - ring, sx + ring, sy + ring)
    if not pin.name:
        return PinSpot(at, unit, None, at, None, box)
    # Labels never wrap next to a pin, so a long name only has shrink + clamp (#1954).
    aside, top = int(w * 0.02), int(h * 0.02)
    # 3.4 % of the short side: 37 px on a 1080p frame, 73 px at 4K, the same in portrait.
    font, wide = cached_pin_label_font(
        pin.name,
        max(12, int(min(w, h) * PIN_LABEL_SHARE)),
        w - 2 * aside,
        max(6, int(w * MIN_PIN_LABEL_RATIO)),
    )
    high = getattr(font, "size", 14)
    x = max(aside, min(w - aside - wide, sx - wide // 2))
    y = max(top, sy - ring - high - round(12 * unit))
    left, up, right, down = font.getbbox(pin.name)
    letters = Box(x + left, y + up, x + right, y + down)
    return PinSpot(at, unit, pin.name, (x, y), font, _around((box, letters)), letters)


def name_beside(pin: Pin, at: tuple[float, float], size: tuple[int, int]) -> PinSpot:
    """A pin among many, with its name in small letters to its right, or to its left at the edge."""
    w, h = size
    unit = min(w, h) / 1080
    ring = round(15 * unit)
    box = Box(at[0] - ring, at[1] - ring, at[0] + ring, at[1] + ring)
    if not pin.name:
        return PinSpot(at, unit, None, at, None, box)
    margin, aside = max(10, int(w * 0.02)), int(w * 0.015)
    small = max(12, int(min(w, h) * 0.018))
    font, wide = cached_pin_label_font(
        pin.name, small, w - 2 * margin, max(6, int(w * MIN_PIN_LABEL_RATIO))
    )
    x = at[0] + aside if at[0] + aside + wide <= w - margin else at[0] - aside - wide
    x = max(margin, min(w - margin - wide, x))
    y = max(margin, min(h - margin, at[1] - int(h * 0.012)))
    left, up, right, down = font.getbbox(pin.name)
    letters = Box(x + left, y + up, x + right, y + down)
    return PinSpot(at, unit, pin.name, (x, y), font, _around((box, letters)), letters)


def _around(boxes: Iterable[Box]) -> Box:
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    return Box(min(lefts), min(tops), max(rights), max(bottoms))


def touch(one: Box, other: Box) -> bool:
    aside = max(one.left - other.right, other.left - one.right)
    over = max(one.top - other.bottom, other.top - one.bottom)
    return max(aside, over) <= 0


def draw_spots(frame: Pixels, spots: Iterable[tuple[PinSpot | None, float]], ink: MapInk) -> Pixels:
    """The places and their names on a frame, in the map's own ink with a fine rim of its paper.
    Each with how much of it shows."""
    for spot, seen in spots:
        if spot is None or seen <= 0:
            continue
        place(frame, np.array(spot.at), spot.unit, ink, seen)
        if spot.name and spot.font is not None:
            _write(frame, spot, ink, seen)
    return frame


def _write(frame: Pixels, spot: PinSpot, ink: MapInk, seen: float) -> None:
    room = round(14 * spot.unit) + 2
    # Whole pixels, for letters cut anew between pixels tremble as a map moves.
    x, y = round(spot.corner[0]), round(spot.corner[1])
    left, top = math.floor(spot.letters.left) - room, math.floor(spot.letters.top) - room
    size = (
        math.ceil(spot.letters.right) + room - left,
        math.ceil(spot.letters.bottom) + room - top,
    )
    letters, rim = Image.new("L", size), Image.new("L", size)
    name, at = spot.name or "", (x - left, y - top)
    ImageDraw.Draw(letters).text(at, name, fill=255, font=spot.font)
    around = rim_of(getattr(spot.font, "size", 14))
    ImageDraw.Draw(rim).text(at, name, fill=255, font=spot.font, stroke_width=around)
    lay(frame, np.asarray(rim, np.float32) / np.float32(255), ink.around, (left, top), seen)
    lay(frame, np.asarray(letters, np.float32) / np.float32(255), ink.letters, (left, top), seen)
