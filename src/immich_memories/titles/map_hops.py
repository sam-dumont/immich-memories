"""Which stops of a trip get a name on its map, and how evenly the point goes."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from .map_way import Floats, Place

if TYPE_CHECKING:
    pass

__all__ = ["gently", "named_stops"]


def _world(place: Place) -> Floats:
    """A place on the map's square, from 0 to 1."""
    latitude, longitude = place
    north = math.asinh(math.tan(math.radians(latitude)))
    return np.array([(longitude + 180.0) / 360.0, (1 - north / math.pi) / 2])


def named_stops(places: Sequence[Place], most: int) -> list[int]:
    """The stops that get a name, in the trip's order: its two ends, then those furthest from
    them, spread over the way."""
    if not places or most < 1:
        return []
    worlds = np.array([_world(place) for place in places])
    chosen = [0] if 1 in {most, len(places)} else [0, len(places) - 1]
    while len(chosen) < min(most, len(places)):
        off = np.hypot(*np.moveaxis(worlds[:, None] - worlds[chosen][None], 2, 0)).min(axis=1)
        off[chosen] = -1.0
        chosen.append(int(off.argmax()))
    return sorted(chosen)


def gently(share: float, soft: float = 0.15) -> float:
    """An even pace that sets off and stops softly."""
    share = min(1.0, max(0.0, share))
    top = 1 / (1 - soft)
    if share < soft:
        return top * share * share / (2 * soft)
    if share > 1 - soft:
        return 1 - top * (1 - share) ** 2 / (2 * soft)
    return top * (share - soft / 2)
