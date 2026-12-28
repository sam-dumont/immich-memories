"""A satellite view as a paper map: its light and dark, and how green it is, in the look's own
palette. The large tones are pressed together and no other colour comes through, so the provider's
pictures, each from another day, don't stand beside each other as patches."""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import cv2
import numpy as np
from PIL import Image

from .map_look import Look
from .map_relief import Seen, Under

_LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
_WATER = np.array((181, 208, 214), np.float32)
# How much of a slope's light or shade reaches red, green and blue.
_SHADE = np.array((1.0, 0.94, 0.78), np.float32)
_SNOWY = np.array((240, 245, 250), np.float32)
_GROWS = np.array((190, 202, 172), np.float32)
# How much of the picture's light and dark, and of its colour, the paper lets through: only a
# breath of it, for this is a printed map.
_DETAIL, _COLOUR = 0.50, 0.34
# How bright the land is on paper, as a share of the paper, and the brightness it is there for.
_LAND, _MIDDLE = 0.86, -1.35
_ROWS = 32


def on_paper(view: Image.Image, look: Look, ground: Under | None = None) -> Image.Image:
    """The view in the look's paper and light. The same place looks the same on the next frame:
    nothing is measured on the frame as a whole. What is known of the `ground` goes before what
    the picture looks like: a green river is water."""
    pixels = np.asarray(view.convert("RGB"))
    high, wide = pixels.shape[:2]
    luma, tone, blue, grows = (np.empty((high, wide), np.float32) for _ in range(4))
    for rows in _bands(high):
        luma[rows], tone[rows], blue[rows], grows[rows] = _read(pixels[rows])
    side = min(high, wide)
    # Water is dark and bluer than anything that grows. Seen softly: waves aren't land.
    picture = _Picture(
        tone, _soft(tone, side / 9), _soft(blue, 1.6), _soft(luma, 1.6),
        _soft(grows, side / 7), _soft(grows, side / 110),
    )  # fmt: skip
    out = np.empty_like(pixels)
    for rows in _bands(high):
        known = None if ground is None else ground.rows(rows)
        _print(out[rows], _Picture(*(part[rows] for part in picture)), look, known)
    return Image.fromarray(out)


class _Picture(NamedTuple):
    """What the paper takes from the picture, some of it seen softly."""

    tone: np.ndarray
    wide: np.ndarray
    blue: np.ndarray
    dark: np.ndarray
    around: np.ndarray
    grows: np.ndarray


def _bands(high: int) -> Iterator[slice]:
    """A few rows at a time: so few stay in the processor's cache, which is most of the speed."""
    yield from (slice(top, top + _ROWS) for top in range(0, high, _ROWS))


def _read(pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    seen = pixels.astype(np.float32) / np.float32(255)
    luma = seen @ _LUMA
    red, green, blue = (seen[..., channel] for channel in range(3))
    grows = np.clip(((green - red) / (luma + 0.12) + 0.02) / 0.2, 0, 1)
    return luma, np.log(luma + 0.06), blue - red, grows


def _print(out: np.ndarray, seen: _Picture, look: Look, ground: Seen | None) -> None:
    water = np.clip((seen.blue - 0.035) / 0.05, 0, 1) * np.clip((0.42 - seen.dark) / 0.12, 0, 1)
    if ground is not None:
        # From close by its shores are the picture's: what is dark there, whatever its colour.
        dim = np.clip((0.46 - seen.dark) / 0.10, 0, 1)
        shores = np.maximum(water, ground.water * ground.known_water * dim)
        water = np.maximum(shores, ground.water * (ground.known - ground.known_land))
        water += (ground.water - water) * ground.known_land
    detail = np.tanh((seen.tone - seen.wide) / 0.45) * 0.45 * (1 - 0.8 * water)
    large = 0.13 * np.tanh((seen.wide - _MIDDLE) / 0.7) * (1 - water)
    # What grows, printed a little softer than the drawing over it.
    grows = seen.around + 0.55 * (seen.grows - seen.around)
    light = np.ones_like(water)
    snow = None
    # From close by nothing is left of the hills, and most of a view has no snow on it.
    if ground is not None and ground.known.any():
        light += (ground.light - 1) * ground.known
        grows += (ground.green - grows) * ground.known_land
        snow = ground.snow * ground.known_land if ground.snow.any() else None
        # The picture was taken under another sun: on a slope its own light and dark would
        # turn a valley into a ridge.
        detail *= 1 - 0.7 * np.clip(np.abs(light - 1) / 0.15, 0, 1) * (1 - water)
        large *= 1 - 0.6 * ground.known
    grows = grows * (1 - water)
    shown = np.exp(_DETAIL * detail + large)
    light -= 1
    wet = water.any()
    tint = np.array(look.tint, np.float32)
    papers = np.array(look.paper, np.float32) * tint * np.float32(_LAND)
    greens, waters = _GROWS * tint, _WATER * tint
    # A colour at a time: numpy is slow over the three colours of a pixel.
    for colour, paper in enumerate(papers):
        land = paper + (greens[colour] - paper) * grows * np.float32(_COLOUR * 1.9)
        if snow is not None:
            land += (_SNOWY[colour] - land) * snow
        if wet:
            land += (waters[colour] - land) * water
        # A shadow is cooler than the land it lies on.
        land *= 1 + light * _SHADE[colour]
        land *= shown
        land += 0.5
        out[..., colour] = np.clip(land, 0, 255, out=land)


def _soft(values: np.ndarray, sigma: float) -> np.ndarray:
    small = max(1, int(sigma // 6))
    if small == 1:
        return np.asarray(cv2.GaussianBlur(values, (0, 0), sigma), np.float32)
    high, wide = values.shape
    size = (max(8, wide // small), max(8, high // small))
    less = cv2.resize(values, size, interpolation=cv2.INTER_AREA)
    less = cv2.GaussianBlur(less, (0, 0), sigma / small, borderType=cv2.BORDER_REPLICATE)
    return np.asarray(cv2.resize(less, (wide, high), interpolation=cv2.INTER_LINEAR), np.float32)
