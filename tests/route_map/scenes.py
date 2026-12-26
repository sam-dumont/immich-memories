"""Invented routes and pictures for the route map's tests."""

from __future__ import annotations

import math

import numpy as np

from immich_memories.route_map.motion import Moments
from immich_memories.route_map.scene import Look, Scene, Stop, Words
from immich_memories.tracks.figures import figures_of
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE

ROUTE = (30, 110, 240)
PICTURE = (200, 40, 160)


def winding(km: float = 12, *, start_km: float = 0, heights: bool = True) -> Line:
    """A route that swings east and west on its way north, from `start_km` along."""
    along = np.arange(start_km * 1000, (start_km + km) * 1000 + 1, 20.0)
    east = 1500 * np.sin(along / 2000)
    return Line(
        along / 1.4,
        LAT + along * 0.8 / METRES_PER_DEGREE,
        LON + east / METRES_PER_DEGREE / math.cos(math.radians(LAT)),
        500 + 250 * np.sin(along / 1700) if heights else np.full_like(along, np.nan),
    )


def picture(width: int = 400, height: int = 300) -> np.ndarray:
    return np.full((height, width, 3), PICTURE, np.uint8)


def scene(look: Look = Look.PAPER, *, lines=None, shares=(0.3, 0.6), words=None, **more) -> Scene:
    """Two pictures by default: in at 2 and 5 seconds, the last gone at 8, 11 seconds in all."""
    lines = lines or [winding()]
    length = sum(line.metres for line in lines)
    enters = [2.0 + 3 * number for number in range(len(shares))]
    return Scene.of(
        lines,
        [Stop(picture(), share * length) for share in shares],
        Moments.of(enters, enters[-1] + 3, enters[-1] + 6),
        look=look,
        colour=ROUTE,
        figures=figures_of(lines, SportFamily.FOOT),
        words=words or Words("Day 2", "12.0 km · 640 m climb"),
        **more,
    )
