"""Lines, dots, cards and words, drawn straight onto a frame."""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from immich_memories.titles.font_chain import title_font
from immich_memories.titles.fonts import bundled_font_path
from immich_memories.tracks.line import Floats

Pixels = NDArray[np.uint8]
Colour = tuple[int, int, int]
# How much of a colour each pixel gets, up to 255.
Mask = NDArray[np.uint8]
# Left, top, right, bottom, in pixels.
Box = tuple[float, float, float, float]
_SHARPER = 2


def lay(
    frame: Pixels, mask: Mask, colour: Colour, at: tuple[int, int] = (0, 0), share: float = 1.0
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
    covered = np.flatnonzero(part)
    rows, columns = np.divmod(covered, x1 - x0)
    where = (rows + y0) * frame.shape[1] + columns + x0
    pixels = frame.reshape(-1, 3)
    under = pixels[where]
    cover = part.ravel()[covered, None] * np.float32(share / 255)
    pixels[where] = (under + (np.array(colour, np.float32) - under) * cover + 0.5).astype(np.uint8)


def blended(under: Pixels, over: Pixels, share: NDArray[np.floating]) -> Pixels:
    """One picture over another of the same size; `share` may be one value a row."""
    shape = under.shape[:2]
    much = np.ascontiguousarray(np.broadcast_to(np.asarray(share, np.float32), shape))
    return np.asarray(cv2.blendLinear(under, over, 1 - much, much), np.uint8)


def as_mask(share: NDArray[np.floating]) -> Mask:
    """Shares from 0 to 1 as a mask."""
    return (share * 255 + 0.5).astype(np.uint8)


def stroke(lines: Sequence[Floats], thick: float, size: tuple[int, int]) -> tuple[Mask, int, int]:
    """A smooth mask of lines in pixels, cut to what they cover, and its top left corner."""
    width, height = size
    # OpenCV counts in fixed point: far outside the frame it would wrap around.
    lines = [np.clip(line, -3 * max(size), 4 * max(size)) for line in lines if len(line) > 1]
    if not lines:
        return np.zeros((0, 0), np.uint8), 0, 0
    edge = math.ceil(thick) + 2
    every = np.concatenate(lines)
    x0, y0 = np.maximum(np.floor(every.min(axis=0)).astype(int) - edge, 0)
    x1, y1 = np.minimum(np.ceil(every.max(axis=0)).astype(int) + edge, (width, height))
    if x1 <= x0 or y1 <= y0:
        return np.zeros((0, 0), np.uint8), 0, 0
    mask = np.zeros(((y1 - y0) * _SHARPER, (x1 - x0) * _SHARPER), np.uint8)
    points = [
        np.round(((line - (x0, y0)) * _SHARPER - 0.5) * 16).astype(np.int32).reshape(-1, 1, 2)
        for line in lines
    ]
    cv2.polylines(mask, points, False, 255, max(1, round(thick * _SHARPER)), cv2.LINE_AA, 4)
    small = cv2.resize(mask, (int(x1 - x0), int(y1 - y0)), interpolation=cv2.INTER_AREA)
    return np.asarray(small, np.uint8), int(x0), int(y0)


def ribbon(
    frame: Pixels, lines: Sequence[Floats], thick: float, colour: Colour, edge: Colour | None
) -> None:
    """A route: a coloured line in a thin edge, lifted off the ground by a soft shadow."""
    size = (frame.shape[1], frame.shape[0])
    if edge is not None:
        mask, left, top = stroke(lines, thick * 1.55, size)
        if mask.size:
            around = max(2, round(thick))
            room = cv2.copyMakeBorder(mask, *(around,) * 4, cv2.BORDER_CONSTANT)
            shade = np.asarray(cv2.GaussianBlur(room, (0, 0), thick / 2.5), np.uint8)
            lay(frame, shade, (0, 0, 0), (left - around, top - around + round(thick / 4)), 0.4)
        lay(frame, mask, edge, (left, top))
    mask, left, top = stroke(lines, thick, size)
    lay(frame, mask, colour, (left, top))


def faint(
    frame: Pixels, lines: Sequence[Floats], thick: float, colour: Colour, share: float
) -> None:
    """A line that is still to come, or past."""
    mask, left, top = stroke(lines, thick, (frame.shape[1], frame.shape[0]))
    lay(frame, mask, colour, (left, top), share)


def disc(
    frame: Pixels, at: Floats, radius: float, colour: Colour, edge: Colour, share: float = 1.0
) -> None:
    """The marker, or a small stop on the line."""
    reach = math.ceil(radius * 2) + 2
    left, top = math.floor(at[0]) - reach, math.floor(at[1]) - reach
    down, across = np.mgrid[0 : 2 * reach, 0 : 2 * reach].astype(np.float32) + 0.5
    away = np.hypot(across + left - at[0], down + top - at[1])
    shade = np.exp(-((np.maximum(away - radius, 0) / (radius * 0.5)) ** 2))
    rim = np.clip(radius + 0.5 - away, 0, 1)
    middle = np.clip(radius * 0.66 + 0.5 - away, 0, 1)
    lay(frame, as_mask(shade), (0, 0, 0), (left, top), 0.4 * share)
    lay(frame, as_mask(rim), edge, (left, top), share)
    lay(frame, as_mask(middle), colour, (left, top), share)


def dim(frame: Pixels, box: Box, share: float) -> None:
    """A soft shade behind words, so they read on snow as on a forest."""
    high = round(box[3] - box[1])
    left, top = round(box[0]) - high, round(box[1]) - high
    lay(frame, _shade(round(box[2] - box[0]), high), (0, 0, 0), (left, top), share)


@lru_cache(maxsize=8)
def _shade(wide: int, high: int) -> Mask:
    """Full behind words this wide and high, and gone their own height away from them."""
    down = np.arange(3 * high, dtype=np.float32)
    across = np.arange(wide + 2 * high, dtype=np.float32)
    beside = np.maximum(np.maximum(high - across, across - high - wide), 0)[None]
    above = np.maximum(np.maximum(high - down, down - 2 * high), 0)[:, None]
    near = np.clip(1 - np.hypot(beside, above) / high, 0, 1)
    return as_mask(near * near * (3 - 2 * near))


def box_around(middle: tuple[float, float], width: float, height: float) -> Box:
    x, y = middle
    return (x - width / 2, y - height / 2, x + width / 2, y + height / 2)


def covered(box: Box, by: Box) -> float:
    """The share of a box that another one lies on."""
    across = min(box[2], by[2]) - max(box[0], by[0])
    down = min(box[3], by[3]) - max(box[1], by[1])
    whole = (box[2] - box[0]) * (box[3] - box[1])
    return max(0.0, across) * max(0.0, down) / whole


class Card:
    """A picture on a white card with round corners and a shadow, drawn at any size and angle."""

    def __init__(self, picture: Pixels, box: tuple[float, float], unit: float, edge: Colour):
        height, width = picture.shape[:2]
        scale = min(box[0] / width, box[1] / height)
        self.width, self.height = round(width * scale), round(height * scale)
        rim, corner = max(2, round(9 * unit)), round(22 * unit)
        around = rim + round(34 * unit)
        inner = cv2.resize(picture, (self.width, self.height), interpolation=cv2.INTER_AREA)
        size = (self.height + 2 * around, self.width + 2 * around)
        colour = np.zeros((*size, 3), np.float32)
        card = _rounded(size, around - rim, corner)
        shade = cv2.GaussianBlur(card, (0, 0), 12 * unit) * 0.5
        shade = np.roll(shade, round(8 * unit), axis=0)
        photo = _rounded(size, around, max(1, corner - rim))
        share = np.maximum(card, shade * (1 - card))
        colour[:] = np.array(edge, np.float32) * card[..., None]
        whole = cv2.copyMakeBorder(inner, *(around,) * 4, cv2.BORDER_REPLICATE).astype(np.float32)
        colour += (whole - colour) * photo[..., None]
        colour *= (share * (card > 0))[..., None]
        # The picture as much as it covers, and how much that is.
        self._layers = [(np.dstack([colour, share * 255]) + 0.5).astype(np.uint8)]
        while min(self._layers[-1].shape[:2]) > 48:
            self._layers.append(cv2.pyrDown(self._layers[-1]))
        self._around = around

    def draw(
        self,
        frame: Pixels,
        middle: tuple[float, float],
        width: float,
        *,
        turn: float = 0,
        share: float = 1,
    ) -> None:
        """The card with its picture `width` pixels wide, turned `turn` degrees."""
        scale = width / self.width
        level = min(len(self._layers) - 1, max(0, math.floor(-math.log2(max(scale, 1e-6)) + 0.35)))
        layer = self._layers[level]
        own = layer.shape[1] / self._layers[0].shape[1]
        reach = math.hypot(*self._layers[0].shape[:2]) * scale / 2 + 2
        x0, y0 = (max(0, math.floor(place - reach)) for place in middle)
        x1, y1 = (
            min(most, math.ceil(place + reach))
            for most, place in zip((frame.shape[1], frame.shape[0]), middle, strict=True)
        )
        if x1 <= x0 or y1 <= y0:
            return
        matrix = cv2.getRotationMatrix2D(
            ((layer.shape[1] - 1) / 2, (layer.shape[0] - 1) / 2), turn, scale / own
        )
        matrix[:, 2] += (
            middle[0] - x0 - layer.shape[1] / 2,
            middle[1] - y0 - layer.shape[0] / 2,
        )
        drawn = cv2.warpAffine(layer, matrix, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
        if share < 1:
            drawn = cv2.convertScaleAbs(drawn, alpha=share)
        open_ = cv2.cvtColor(cv2.bitwise_not(drawn[..., 3]), cv2.COLOR_GRAY2RGB)
        part = frame[y0:y1, x0:x1]
        under = cv2.multiply(part, open_, scale=1 / 255)
        part[:] = cv2.add(under, cv2.cvtColor(drawn, cv2.COLOR_RGBA2RGB))


def _rounded(size: tuple[int, int], inset: int, corner: int) -> NDArray[np.float32]:
    """A rounded rectangle `inset` pixels inside a mask of this size."""
    height, width = size
    down = np.abs(np.arange(height) + 0.5 - height / 2) - (height / 2 - inset - corner)
    across = np.abs(np.arange(width) + 0.5 - width / 2) - (width / 2 - inset - corner)
    away = np.hypot(np.maximum(down, 0)[:, None], np.maximum(across, 0)[None])
    inside = np.minimum(np.maximum(down[:, None], across[None]), 0)
    return np.clip(corner + 0.5 - away - inside, 0, 1).astype(np.float32)


@lru_cache(maxsize=64)
def _glyphs(words: str, size: int, bold: bool) -> tuple[Mask, Mask, int]:
    path = bundled_font_path("Montserrat", "Bold" if bold else "Medium")
    if path is None:
        raise FileNotFoundError("The app's own title font is missing")
    font = title_font(path, size, bold=bold)
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), words, font=font)
    around = max(4, size // 3)
    canvas = Image.new("L", (math.ceil(box[2]) + 2 * around, math.ceil(box[3]) + 2 * around))
    ImageDraw.Draw(canvas).text((around, around), words, font=font, fill=255)
    mask = np.asarray(canvas, np.uint8)
    shade = cv2.GaussianBlur(cv2.dilate(mask, np.ones((3, 3))), (0, 0), max(1.0, size / 7))
    return mask, np.asarray(shade, np.uint8), around


def text_width(words: str, size: int, bold: bool) -> int:
    mask, _, around = _glyphs(words, size, bold)
    return mask.shape[1] - 2 * around


def write(
    frame: Pixels,
    words: str,
    at: tuple[float, float],
    size: int,
    colour: Colour,
    *,
    bold: bool = False,
    share: float = 1.0,
    shaded: bool = True,
) -> None:
    """Words with their top left corner at `at`; `shaded` keeps them readable on a picture."""
    if share <= 0 or not words:
        return
    mask, shade, around = _glyphs(words, size, bold)
    corner = (round(at[0]) - around, round(at[1]) - around)
    if shaded:
        lay(frame, shade, (0, 0, 0), corner, 0.75 * share)
    lay(frame, mask, colour, corner, share)
