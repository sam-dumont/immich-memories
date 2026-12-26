"""The colours of a route: vivid, each clear of the others, readable on a photo and on paper."""

from __future__ import annotations

import colorsys
from collections.abc import Sequence

import numpy as np

from immich_memories.route_map.ink import Colour, Pixels

PALETTE: tuple[Colour, ...] = (
    (38, 168, 255),
    (236, 72, 153),
    (24, 190, 140),
    (150, 104, 255),
    (36, 92, 224),
    (112, 176, 40),
)


def of_a_journey(first: int, day: int) -> Colour:
    """A journey's days go through the palette, starting where the film's seed says."""
    return PALETTE[(first + day) % len(PALETTE)]


def nearest_to(pictures: Sequence[Pixels], first: int) -> Colour:
    """The palette's colour closest to the strongest one in the pictures; `first` when they
    have none to speak of."""
    pixels = np.concatenate([picture[::16, ::16].reshape(-1, 3) for picture in pictures])
    pixels = pixels.astype(np.float32) / 255
    high, low = pixels.max(axis=1), pixels.min(axis=1)
    vivid = high - low
    strong = pixels[(vivid > 0.35) & (high > 0.3)]
    if len(strong) < 0.02 * len(pixels):
        return PALETTE[first % len(PALETTE)]
    # Hues go round, so they are averaged as directions, the vivid ones counting for more.
    hues = np.array([colorsys.rgb_to_hsv(*row)[0] for row in strong.tolist()]) * 2 * np.pi
    weight = strong.max(axis=1) - strong.min(axis=1)
    hue = float(np.angle((np.exp(1j * hues) * weight).sum()))

    def away(colour: Colour) -> float:
        own = colorsys.rgb_to_hsv(*(part / 255 for part in colour))[0] * 2 * np.pi
        return abs(float(np.angle(np.exp(1j * (own - hue)))))

    return min(PALETTE, key=away)
