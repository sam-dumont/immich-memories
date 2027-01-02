"""Every colour on a map: what is drawn on the ground, and the ground itself.

What lies on a map is one set, `MapInk`: line, points, names and what is around them
belong together, and whoever draws takes the whole set. A colour for a map is set here and nowhere else.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np

__all__ = [
    "Land",
    "PLAINS_LAND",
    "MapInk",
    "NO_NAME_GROUND",
    "NO_TILES_GROUND",
    "SATELLITE_PIN",
    "Colour",
    "hex_of",
]

Colour = tuple[int, int, int]
# How much of the ink is in its lightest shade.
_LIGHTEST = 0.3


@dataclass(frozen=True)
class MapInk:
    """What is drawn on one map."""

    # The way, the moving point and the heart of every pin.
    line: Colour
    # The light around them.
    rim: Colour
    # A stretch of the way that a map points out.
    marked: Colour
    # The hint of a way behind a hill.
    hidden: Colour
    # The soft shadow of the way and the points on the land.
    shadow: Colour
    letters: Colour
    # Behind the letters.
    around: Colour

    def steps(self, many: int) -> list[Colour]:
        """Shades of the line's ink, from nearly the light around it to the ink itself."""
        light, dark = (np.array(colour, float) for colour in (self.rim, self.line))
        shades = light + (dark - light) * np.linspace(_LIGHTEST, 1.0, many)[:, None]
        return [(int(red), int(green), int(blue)) for red, green, blue in np.rint(shades)]


# A satellite map whose tiles didn't come, and the card of a place in a film without maps.
NO_TILES_GROUND: Colour = (40, 50, 60)
NO_NAME_GROUND: Colour = (30, 30, 35)
# The heart of a pin on the still satellite views.
SATELLITE_PIN: Colour = (232, 93, 74)


@dataclass(frozen=True)
class Land:
    """The colours of a painted country: each kind of ground low and high up, as rrggbb, and the
    air over it."""

    kinds: Mapping[str, tuple[str, str]] = field(repr=False)
    haze: Colour
    sky: Colour


PLAINS_LAND = Land(
    kinds={
        "tree": ("8f9873", "838d6c"),
        "shrub": ("a9a67c", "a29e77"),
        "grass": ("bfbe92", "b6b48b"),
        "crop": ("d6c79f", "cdbd95"),
        "built": ("cdbfae", "c6b8a7"),
        "bare": ("cfbd9c", "c5b392"),
        "snow": ("eef1f3", "f4f6f7"),
        "water": ("8aa9b0", "8aa9b0"),
        "wet": ("a7a883", "a7a883"),
    },
    haze=(228, 219, 206),
    sky=(196, 204, 210),
)


def hex_of(colour: Colour) -> str:
    return "#{:02x}{:02x}{:02x}".format(*colour)
