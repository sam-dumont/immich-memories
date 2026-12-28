"""The look of a film's maps: a paper map the satellite shows through.

The ink of the way, the points and the names is worked out from the ground the way crosses, so
that it reads all along and still belongs there.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from immich_memories.titles.map_colours import Colour, MapInk

__all__ = ["BLUE", "ON_PAPER", "Look", "contrast", "ink_on"]

Floats = NDArray[np.float64]


@dataclass(frozen=True)
class Look:
    """A map's paper, its light and its ink."""

    paper: Colour
    # What the paper's light does to the colours of the land.
    tint: tuple[float, float, float]
    # The hue of the ink, in degrees of OKLCH, and the most colour it may have.
    hue: float
    vivid: float
    # Where the light on the hills comes from, and how high it stands, in degrees.
    sun: tuple[float, float]
    # How dark a hill's shadow on the land is, and how steeply a tilted map is seen, in degrees.
    shadow: float
    pitch: float


BLUE = Look(
    paper=(240, 236, 226),
    tint=(1.0, 1.0, 1.0),
    hue=262,
    vivid=0.13,
    sun=(300, 30),
    shadow=0.35,
    pitch=64,
)

# The contrast at which a line reads well; past it, being darker gains nothing.
_ENOUGH = 4.2
# Words are the darkest of the ink: they stand straight on the land.
_LETTERS_VIVID = 0.06
_LMS = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
_LAB = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
)


def _linear(colour: Floats) -> Floats:
    share = np.asarray(colour, float) / 255
    return np.where(share <= 0.04045, share / 12.92, ((share + 0.055) / 1.055) ** 2.4)


def _light(colour: Floats) -> Floats:
    return _linear(colour) @ np.array([0.2126, 0.7152, 0.0722])


def contrast(one: Floats, other: Floats) -> Floats:
    a, b = _light(np.asarray(one, float)), _light(np.asarray(other, float))
    return (np.maximum(a, b) + 0.05) / (np.minimum(a, b) + 0.05)


def _rgb(light: float, colour: float, hue: float) -> Colour | None:
    """An OKLCH colour, None where a screen has none like it."""
    turn = np.radians(hue)
    lab = np.array([light, colour * np.cos(turn), colour * np.sin(turn)])
    linear = np.linalg.inv(_LMS) @ (np.linalg.inv(_LAB) @ lab) ** 3
    if (linear < -0.002).any() or (linear > 1.002).any():
        return None
    linear = np.clip(linear, 0, 1)
    share = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    red, green, blue = (round(float(part) * 255) for part in share)
    return red, green, blue


def ink_on(ground: NDArray[np.uint8], look: Look) -> MapInk:
    """The look's ink on this ground, the pixels the way crosses: the calmest of its hue that
    reads nearly everywhere."""
    pixels = np.asarray(ground, float).reshape(-1, 3)
    best, line = -1.0, (30, 60, 120)
    for light in np.arange(0.28, 0.50, 0.02):
        for colour in np.arange(0.02, look.vivid + 0.001, 0.01):
            found = _rgb(float(light), float(colour), look.hue)
            if found is None:
                continue
            reads = min(float(np.percentile(contrast(np.array(found), pixels), 5)), _ENOUGH)
            worth = reads / _ENOUGH + 1.2 * float(colour) - 0.5 * abs(float(light) - 0.40)
            if worth > best:
                best, line = worth, found
    red, green, blue = (min(255, round(255 - (255 - part) * 0.6)) for part in look.paper)
    rim = (red, green, blue)
    letters = _rgb(0.25, min(look.vivid, _LETTERS_VIVID), look.hue) or line
    return MapInk(line, rim, rim, line, (32, 40, 48), letters, rim)


# The ink before anything is known of the ground.
ON_PAPER = ink_on(np.array([BLUE.paper], np.uint8), BLUE)
