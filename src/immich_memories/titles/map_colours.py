"""Every colour on a map: what is drawn on the ground, and the ground itself.

What lies on a map is one set, `MapInk`: points, names and what is around them belong
together, and whoever draws takes the whole set. A colour for a map is set here and nowhere else.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "MapInk",
    "NO_NAME_GROUND",
    "NO_TILES_GROUND",
    "SATELLITE_PIN",
    "Colour",
    "hex_of",
]

Colour = tuple[int, int, int]


@dataclass(frozen=True)
class MapInk:
    """What is drawn on one map."""

    # The heart of every pin.
    line: Colour
    # The light around it.
    rim: Colour
    # The soft shadow of the pins on the land.
    shadow: Colour
    letters: Colour
    # Behind the letters.
    around: Colour


# A satellite map whose tiles didn't come, and the card of a place in a film without maps.
NO_TILES_GROUND: Colour = (40, 50, 60)
NO_NAME_GROUND: Colour = (30, 30, 35)
# The heart of a pin on the still satellite views.
SATELLITE_PIN: Colour = (232, 93, 74)


def hex_of(colour: Colour) -> str:
    return "#{:02x}{:02x}{:02x}".format(*colour)
