"""How much there is to say about a surface: how rare it is, and how long somebody travelled
on it.

The shares are the ones OpenStreetMap publishes for its ways (taginfo.openstreetmap.org, December
2026, ODbL). A surface is worth as many bits as it is rarer than what is normal, so tarmac says
nothing at all, and none is special here.

A word stands for the surfaces that OpenStreetMap's own descriptions make one thing to look at.
What it calls a rough description (`unpaved`, `ground`) has none: it could be any of the others.
"""

from __future__ import annotations

import math

__all__ = ["BAR", "WORDS", "bits_of", "score_of"]

# OpenStreetMap's value: its share of the ways with a surface, and the film's word for it.
_SURFACES = {
    # Natural stones, cut or not.
    "sett": (0.0081, "cobbles"),
    "cobblestone": (0.0016, "cobbles"),
    "unhewn_cobblestone": (0.0007, "cobbles"),
    # Small stones, loose or rolled, broken or round.
    "gravel": (0.0299, "gravel"),
    "compacted": (0.0190, "gravel"),
    "fine_gravel": (0.0072, "gravel"),
    "pebblestone": (0.0019, "gravel"),
    # "Exposed earth/soil/dirt but it is not sand or gravel or rock", all three.
    "dirt": (0.0250, "earth"),
    "earth": (0.0019, "earth"),
    "soil": (0.0001, "earth"),
    "grass": (0.0201, "grass"),
    "sand": (0.0085, "sand"),
}
WORDS = {surface: word for surface, (_, word) in _SURFACES.items()}
# What an ordinary way is worth, over all the values there are: only what is above it counts.
_NORMAL_BITS = 2.77
# From here on a surface is worth showing.
BAR = 15.0


def bits_of(surface: str) -> float:
    share, _ = _SURFACES[surface]
    return max(0.0, -math.log2(share) - _NORMAL_BITS)


def score_of(bits: float, minutes: float) -> float:
    """Bits times the doublings of time, so an hour on something rare beats a day on the usual."""
    return bits * math.log2(1 + minutes)
