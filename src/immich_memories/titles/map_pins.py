"""The pins of a satellite map and their names, each where there is room for it."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from immich_memories.route_map.ink import Pixels, font_of_maps, lay, rim_of
from immich_memories.route_map.marks import place
from immich_memories.tracks.line import Floats

from .font_chain import title_font
from .fonts import FontWeight
from .map_colours import MapInk

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


class Lettering(NamedTuple):
    """How large names are, of the frame's short side, and how heavy."""

    share: float
    weight: FontWeight
    stack: bool = False
    wrap: bool = False


# On a map of one or two places, under a title; and on one of a whole way, read at arm's length.
QUIET, CLEAR = Lettering(0.034, "SemiBold"), Lettering(0.052, "Bold")
# Font floor as a fraction of frame width: 10px at a 1080-wide frame, so a 4K render does not
# stop shrinking at a 1080p-sized minimum.
MIN_PIN_LABEL_RATIO = 10 / 1080
# What stays free between two names, and between a name and the middle of the way, of the
# frame's short side.
_ROOM, _OFF_THE_WAY = 0.012, 0.013
# A pin comes up over this much of the flight.
_COMES_IN = 0.06


class Box(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Pin:
    """A place with an optional name. `side` is where the name stands from it, `since` the point
    of the flight from which it has room for good."""

    lat: float = field(repr=False)
    lon: float = field(repr=False)
    name: str | None = field(default=None, repr=False)
    side: str = "above"
    since: float | None = None
    letters: Lettering = QUIET
    # Extra pixels between this pin and its lettering on a crowded route.
    gap: float = 0.0

    def share(self, progress: float) -> float:
        """How much of it shows at a point of the flight, whole when the camera lands."""
        if self.since is None:
            return 1.0
        return min(1.0, max(0.0, (progress - self.since) / min(_COMES_IN, 1.0 - self.since)))


SIDES = (
    "above",
    "right",
    "left",
    "below",
    "above right",
    "above left",
    "below right",
    "below left",
)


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
    # How far the edge of the frame has pushed the name onto its place.
    pushed: float = 0.0
    rows: tuple[str, ...] = field(default=(), repr=False)


@lru_cache(maxsize=256)
def cached_pin_label_font(
    name: str, base_size: int, max_width: int, min_size: int, weight: FontWeight = "SemiBold"
) -> tuple[Font, int]:
    """The largest font a name fits its width in, in the letters of the maps' other words."""
    path = font_of_maps(weight)
    size = base_size
    while True:
        font = title_font(path, size)
        left, _, right, _ = font.getbbox(name)
        if right - left <= max_width or size <= min_size:
            return font, math.ceil(right - left)
        size -= 1


def by_weight(count: int) -> list[int]:
    """The stops of a trip from the one that matters most: where it starts, where it ends, and
    then those on the way."""
    return [0, *([count - 1] if count > 1 else []), *range(1, count - 1)] if count else []


@lru_cache(maxsize=256)
def _caption(
    name: str, letters: Lettering, size: tuple[int, int]
) -> tuple[Font, tuple[str, ...], int, int]:
    """Keep the climb name above its figures when they would shrink it."""
    w, h = size
    base = max(12, int(min(w, h) * letters.share))
    limit = w - 2 * int(w * 0.02)
    floor = max(6, int(w * MIN_PIN_LABEL_RATIO))
    font, wide = cached_pin_label_font(name, base, limit, floor, letters.weight)
    rows: tuple[str, ...] = (name,)
    if letters.wrap and " " in name:
        choices = ((name[:i], name[i + 1 :]) for i, char in enumerate(name) if char == " ")
        rows = min(choices, key=lambda pair: max(font.getlength(row) for row in pair))
    elif letters.stack and " · " in name and getattr(font, "size", base) < base:
        rows = tuple(name.split(" · ", 1))
    if len(rows) > 1:
        for row in rows:
            font, _ = cached_pin_label_font(row, base, limit, floor, letters.weight)
            base = getattr(font, "size", base)
        wide = math.ceil(max(font.getbbox(row)[2] - font.getbbox(row)[0] for row in rows))
    high = getattr(font, "size", 14)
    return font, rows, wide, high + (len(rows) - 1) * (high + 2)


def spot_of(pin: Pin, at: tuple[float, float], size: tuple[int, int]) -> PinSpot | None:
    """Where a pin and its name stand on a frame this large, None when it is out of sight."""
    w, h = size
    (sx, sy), unit = at, min(w, h) / 1080
    ring = round(15 * unit)
    margin = ring * 3
    if sx < -margin or sx > w + margin or sy < -margin or sy > h + margin:
        return None
    box = Box(sx - ring, sy - ring, sx + ring, sy + ring)
    if not pin.name:
        return PinSpot(at, unit, None, at, None, box)
    aside, top = int(w * 0.02), int(h * 0.02)
    font, rows, wide, high = _caption(pin.name, pin.letters, size)
    # Clear of the travelling point too, which ends its way on a place.
    beside = round(28 * unit)
    x, y = {
        "above": (sx - wide // 2, sy - ring - high - round(12 * unit)),
        "right": (sx + beside, sy - round(high * 0.6)),
        "left": (sx - beside - wide, sy - round(high * 0.6)),
        "below": (sx - wide // 2, sy + ring),
        "above right": (sx + ring * 0.8, sy - ring - high),
        "above left": (sx - ring * 0.8 - wide, sy - ring - high),
        "below right": (sx + ring * 0.8, sy + ring * 0.6),
        "below left": (sx - ring * 0.8 - wide, sy + ring * 0.6),
    }[pin.side]
    x += pin.gap * (("right" in pin.side) - ("left" in pin.side))
    y += pin.gap * (("below" in pin.side) - ("above" in pin.side))
    inside = max(aside, min(w - aside - wide, x)), max(top, y)
    pushed = inside[1] - y + (abs(inside[0] - x) if pin.side in {"left", "right"} else 0)
    x, y = inside
    boxes = []
    step = getattr(font, "size", 14) + 2
    for number, row in enumerate(rows):
        left, up, right, down = font.getbbox(row)
        start = y + number * step
        boxes.append(Box(x + left, start + up, x + right, start + down))
    letters = _around(boxes)
    return PinSpot(at, unit, pin.name, (x, y), font, _around((box, letters)), letters, pushed, rows)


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


def _apart(one: Box, other: Box) -> float:
    """The pixels between two boxes, none when they touch."""
    aside = max(one.left - other.right, other.left - one.right)
    over = max(one.top - other.bottom, other.top - one.bottom)
    return max(0.0, aside, over)


def touch(one: Box, other: Box) -> bool:
    return _apart(one, other) == 0


def clear_of(box: Box, other: Box, size: tuple[int, int]) -> float:
    """How far a box is from another: 1 with all the room it wants, 0 when they touch."""
    return min(1.0, _apart(box, other) / (_ROOM * min(size)))


def _free(box: Box, taken: Iterable[Box], size: tuple[int, int]) -> bool:
    return all(clear_of(box, other, size) >= 1 for other in taken)


def outside(spot: PinSpot, size: tuple[int, int]) -> bool:
    """Whether the edge cuts a place off, so that a name would stand there without it."""
    room = 15 * spot.unit
    return not all(room < at < most - room for at, most in zip(spot.at, size, strict=True))


def covers(pin: Pin, *, at: tuple[float, float], size: tuple[int, int], way: Floats | None) -> int:
    """How many places of the way lie under a name."""
    spot = spot_of(pin, at, size)
    if spot is None or way is None or not len(way):
        return 0
    return _covered(spot.letters, way, _OFF_THE_WAY * min(size))


def _covered(letters: Box, way: Floats, room: float) -> int:
    across = (way[:, 0] > letters.left - room) & (way[:, 0] < letters.right + room)
    down = (way[:, 1] > letters.top - room) & (way[:, 1] < letters.bottom + room)
    return int((across & down).sum())


def _positions(pin: Pin, at: tuple[float, float], size: tuple[int, int], way: Floats | None):
    """Try sides with room outside the painted rim first. Keep the minimum gap on tight maps."""
    tight = []
    for side in SIDES:
        tried = replace(pin, side=side)
        spot = spot_of(tried, at, size)
        if spot is None:
            continue
        if way is not None and len(way):
            room = _OFF_THE_WAY * min(size)
            if _covered(spot.letters, way, room):
                continue
            # _write rounds the corner to a pixel and paints a rim around the glyphs.
            rim = rim_of(getattr(spot.font, "size", 14))
            if _covered(spot.letters, way, room + rim + 0.5):
                tight.append((tried, spot))
                continue
        yield tried, spot
    yield from tight


def with_room(
    pins: Sequence[Pin],
    views: Sequence[tuple[float, Sequence[tuple[float, float]]]],
    taken: Sequence[Box],
    size: tuple[int, int],
    way: Floats | Callable[[int], Floats] | None = None,
    stays_clear: Callable[[Pin, int], bool] | None = None,
    together: Callable[[int, int], bool] | None = None,
) -> list[Pin]:
    """The pins there is room for where the camera lands, the first ones first, each with its
    name on the side where it fits. One that finds none goes, and its name with it.

    `views` are points of the flight, the landing last, and where each pin is on the frame there.
    Temporary pins may supply the visible way and which pairs ever show together by pin number.
    No name stands on the `way`, nor where `stays_clear` says that a pin of this number, with its
    name on this side, would cover it before. A pin comes up once nothing is in its way any more: it never goes
    again.
    """
    kept: list[tuple[Pin, int]] = []
    placed: list[tuple[int, Box]] = []
    for number, (pin, at) in enumerate(zip(pins, views[-1][1], strict=True)):
        boxes = [*taken, *(box for i, box in placed if together is None or together(number, i))]
        visible = way(number) if callable(way) else way
        for tried, spot in _positions(pin, at, size, visible):
            if not _free(spot.box, boxes, size):
                continue
            if stays_clear is None or stays_clear(tried, number):
                kept.append((tried, number))
                placed.append((number, spot.box))
                break
    return [
        replace(pin, since=_since(kept[: index + 1], views[:-1], taken, size))
        for index, (pin, _) in enumerate(kept)
    ]


def _since(
    kept: Sequence[tuple[Pin, int]],
    views: Sequence[tuple[float, Sequence[tuple[float, float]]]],
    taken: Sequence[Box],
    size: tuple[int, int],
) -> float:
    """From which point of the flight on nothing is in the way of the last of these pins."""
    for progress, places in reversed(views):
        *before, own = [spot_of(pin, places[at], size) for pin, at in kept]
        boxes = [*taken, *(spot.box for spot in before if spot is not None)]
        if own is None or outside(own, size) or not _free(own.box, boxes, size):
            return progress
    return 0.0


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
    height = getattr(spot.font, "size", 14)
    for number, row in enumerate(spot.rows or (spot.name or "",)):
        at = (x - left, y - top + number * (height + 2))
        ImageDraw.Draw(letters).text(at, row, fill=255, font=spot.font)
        ImageDraw.Draw(rim).text(at, row, fill=255, font=spot.font, stroke_width=rim_of(height))
    lay(frame, np.asarray(rim, np.float32) / np.float32(255), ink.around, (left, top), seen)
    lay(frame, np.asarray(letters, np.float32) / np.float32(255), ink.letters, (left, top), seen)
