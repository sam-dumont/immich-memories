"""Colour laid straight onto a frame through a mask: the line and the words of a map."""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Protocol

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from immich_memories.titles.font_chain import title_font
from immich_memories.titles.fonts import BUNDLED_FONTS_DIR, FontWeight, bundled_font_path
from immich_memories.titles.map_colours import Colour, MapInk
from immich_memories.tracks.line import Floats

__all__ = [
    "HARDLY",
    "Inker",
    "Layer",
    "Pixels",
    "Shares",
    "Stroke",
    "Text",
    "font_of_maps",
    "lay",
    "ribbon",
    "rim_of",
    "runs_of",
    "stroke",
]

Pixels = NDArray[np.uint8]
# How much of a colour each pixel gets, from 0 to 1.
Shares = NDArray[np.float32]

_SHARPER = 2
# Too little of a colour to see.
HARDLY = 0.002
# How much wider a marked part of the way is.
_BROADER = 1.3
# How much of a line its shades take: the rest is their edge.
SHADES_WITHIN = 0.62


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
    # A line covers a hundredth of the box around it: only its own pixels are touched.
    part = mask[y0 - top : y1 - top, x0 - left : x1 - left]
    # OpenCV finds them several times as fast as NumPy.
    there = cv2.findNonZero((part > HARDLY).view(np.uint8))
    if there is None:
        return
    columns, rows = np.asarray(there, np.intp).reshape(-1, 2).T
    cover = part[rows, columns, None] * np.float32(share)
    under = frame[rows + y0, columns + x0].astype(np.float32)
    drawn = under + (np.array(colour, np.float32) - under) * cover + 0.5
    frame[rows + y0, columns + x0] = drawn.astype(np.uint8)


class Stroke(NamedTuple):
    """A piece of a line in pixels, and how wide it is at each of its points."""

    points: Floats
    wide: Floats


class Layer(NamedTuple):
    """Pieces of a line in one colour, how much of it, and how softly: the deviation in pixels of
    what blurs their edges."""

    runs: Sequence[Stroke]
    colour: Colour
    share: float
    soft: float = 0.0


class Inker(Protocol):
    """Something that lays layers onto a frame, or says that it can't."""

    def ink(self, frame: Pixels, layers: Sequence[Layer]) -> bool: ...


def ribbon(
    frame: Pixels,
    points: Floats,
    wide: Floats,
    seen: NDArray[np.bool_],
    unit: float,
    ink: MapInk,
    *,
    marked: bool = False,
    steps: Sequence[NDArray[np.bool_]] = (),
    chip: Inker | None = None,
) -> None:
    """The way so far: a soft shadow on the ground, a hair of light around it, a calm core. A
    `marked` part is the other way round, bright in a dark edge, and a little broader: on a phone
    a line's edge can't be told from its core. With `steps`, the points of each shade from light to
    dark, the core has those, in the same dark edge.

    Where a hill stands before it, only a hint of it shows. A point with no width isn't drawn.
    """
    behind = runs_of(points, wide * 0.8, ~seen)
    front = runs_of(points, wide * (_BROADER if marked else 1.0), seen)
    rim, edge, core = (2.6, ink.line, ink.marked) if marked else (2.8, ink.rim, ink.line)
    layers = [
        Layer(behind, ink.hidden, 0.34),
        _shadow(front, unit, ink.shadow),
        Layer([Stroke(run.points, run.wide + 2 * rim * unit) for run in front], edge, 0.9),
        Layer(front, ink.line if steps else core, 1.0),
    ]
    if steps:
        layers += [
            Layer(runs_of(points, wide * SHADES_WITHIN, seen & here), shade, 1.0)
            for shade, here in zip(ink.steps(len(steps)), steps, strict=True)
        ]
    if chip is None or not chip.ink(frame, layers):
        for layer in layers:
            _lay_one(frame, layer)


def runs_of(points: Floats, wide: Floats, where: NDArray[np.bool_]) -> list[Stroke]:
    """The pieces of a line for which something holds, each with the point it goes on to."""
    where = where & (wide > 0.05)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], where.astype(np.int8), [0]))))
    runs = []
    for first, after in edges.reshape(-1, 2).tolist():
        part = slice(max(0, first - 1) if wide[max(0, first - 1)] > 0.05 else first, after)
        if part.stop - part.start > 1:
            runs.append(Stroke(points[part], wide[part]))
    return runs


def _drawn(runs: Sequence[Stroke], size: tuple[int, int]) -> tuple[Shares, int, int] | None:
    """A smooth mask of the runs, cut to what they cover, and its top left corner."""
    width, height = size
    if not runs:
        return None
    # OpenCV counts in fixed point: far outside the frame it would wrap around.
    lines = [np.clip(run.points, -3 * max(size), 4 * max(size)) for run in runs]
    edge = math.ceil(max(float(run.wide.max()) for run in runs)) + 2
    every = np.concatenate(lines)
    x0, y0 = np.maximum(np.floor(every.min(axis=0)).astype(int) - edge, 0).tolist()
    x1, y1 = np.minimum(np.ceil(every.max(axis=0)).astype(int) + edge, size).tolist()
    if x1 <= x0 or y1 <= y0:
        return None
    mask = np.zeros(((y1 - y0) * _SHARPER, (x1 - x0) * _SHARPER), np.uint8)
    for line, run in zip(lines, runs, strict=True):
        at = np.round(((line - (x0, y0)) * _SHARPER - 0.5) * 16).astype(np.int32)
        thick = np.maximum(1, np.round(run.wide * _SHARPER)).astype(int)
        # One stroke for each stretch of the same width.
        cuts = [0, *(np.flatnonzero(np.diff(thick)) + 1).tolist(), len(at) - 1]
        for first, last in zip(cuts, cuts[1:], strict=False):
            if last > first:
                piece = at[first : last + 1].reshape(-1, 1, 2)
                cv2.polylines(mask, [piece], False, 255, int(thick[first]), cv2.LINE_AA, 4)
    small = cv2.resize(mask, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
    return np.asarray(small, np.float32) / np.float32(255), x0, y0


def stroke(frame: Pixels, runs: Sequence[Stroke], colour: Colour, share: float) -> None:
    _lay_one(frame, Layer(runs, colour, share))


def _lay_one(frame: Pixels, layer: Layer) -> None:
    if (drawn := _drawn(layer.runs, (frame.shape[1], frame.shape[0]))) is None:
        return
    mask, left, top = drawn
    if layer.soft > 0:
        around = max(2, round(2.5 * layer.soft))
        room = cv2.copyMakeBorder(mask, *(around,) * 4, cv2.BORDER_CONSTANT)
        mask = np.asarray(cv2.GaussianBlur(room, (0, 0), layer.soft), np.float32)
        left, top = left - around, top - around
    lay(frame, mask, layer.colour, (left, top), layer.share)


def _shadow(runs: Sequence[Stroke], unit: float, colour: Colour) -> Layer:
    """A little below the line."""
    below = [Stroke(run.points + (0, round(3 * unit)), run.wide * 1.5) for run in runs]
    return Layer(below, colour, 0.45, 4 * unit)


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


def font_of_maps(weight: FontWeight) -> Path:
    """The letters of every word on a map."""
    path = bundled_font_path("Outfit", weight)
    if weight == "Bold":
        # WHY not in the family's list of weights: titles take the heaviest one there.
        path = BUNDLED_FONTS_DIR / "outfit" / "latin-700-normal.ttf"
    if path is None or not path.exists():
        raise FileNotFoundError("The font of the maps is missing")
    return path


@lru_cache(maxsize=256)
def _letters(
    words: str, size: int, weight: FontWeight
) -> tuple[Shares, Shares, float, float, float]:
    font = title_font(font_of_maps(weight), size)
    room = size // 2 + 1
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), words, font=font)
    shape = math.ceil(box[2]) + 2 * room, math.ceil(box[3]) + 2 * room
    letters, rim = Image.new("L", shape), Image.new("L", shape)
    ImageDraw.Draw(letters).text((room, room), words, font=font, fill=255)
    ImageDraw.Draw(rim).text((room, room), words, font=font, fill=255, stroke_width=rim_of(size))
    masks = [np.asarray(canvas, np.float32) / np.float32(255) for canvas in (letters, rim)]
    return masks[0], masks[1], float(box[2]), float(box[1]), float(box[3])
