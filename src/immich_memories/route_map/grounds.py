"""How the ground under a way looks on a map: cobbles are light beads in the line, loose stones
dark beads on a light one, a path a bright core in a dark edge. What nobody knows is the plain
line, as tarmac is.
"""

from __future__ import annotations

import math
from enum import StrEnum
from typing import NamedTuple

import numpy as np

from immich_memories.route_map.ink import Pixels, Stroke, stroke
from immich_memories.titles.map_colours import MapInk
from immich_memories.tracks.line import Floats

__all__ = ["EVERY", "Look", "Mark", "draw_beads", "look_of", "spread"]

# From one bead to the next, and how wide one is, both as many times the width of the line.
EVERY = 1.9


class Look(StrEnum):
    """A marked part of the way, by its drawing and not by its shade alone."""

    STONES = "stones"
    LOOSE = "loose"
    BRIGHT = "bright"


_LOOKS = {"cobbles": Look.STONES, "gravel": Look.LOOSE, "sand": Look.LOOSE}
_BEAD = {Look.STONES: 0.62, Look.LOOSE: 0.95}


class Mark(NamedTuple):
    """A part of the way that is pointed out, from metre to metre along it."""

    since: float
    until: float
    look: Look = Look.BRIGHT


def look_of(word: str) -> Look:
    return _LOOKS.get(word, Look.BRIGHT)


def spread(since: float, until: float, every: float, closer: float) -> tuple[Floats, Floats]:
    """Where beads lie on a part of the way and how much of each there is. They stay where they
    are on the ground: as a camera comes `closer`, by this factor, new ones grow between them."""
    halved = max(0.0, math.log2(max(closer, 1.0)))
    apart = every / 2 ** math.floor(halved)
    places = [_between(since, until, apart, 0.0), _between(since, until, apart, 0.5)]
    grown = halved % 1
    along = np.concatenate(places)
    sizes = np.concatenate((np.ones(len(places[0])), np.full(len(places[1]), grown)))
    return along[sizes > 0.02], sizes[sizes > 0.02]


def _between(since: float, until: float, every: float, shifted: float) -> Floats:
    first, last = math.ceil(since / every - shifted), math.floor(until / every - shifted)
    return (np.arange(first, last + 1) + shifted) * every


def draw_beads(
    frame: Pixels, at: Floats, wide: Floats, look: Look, ink: MapInk, share: float = 1.0
) -> None:
    """Beads on the line that lies under them, as wide as it is at each."""
    colour = ink.marked if look is Look.STONES else ink.line
    beads = [
        Stroke(np.array([place, place + 0.01]), np.full(2, each * _BEAD[look]))
        for place, each in zip(at, wide, strict=True)
        if each > 0.5
    ]
    stroke(frame, beads, colour, share)
