"""The still map a trip opens on when nobody said where home is.

First the map with the trip's title on it. Once that is gone the stops come up in the order of the
trip, each with its name, and at the end all of them stand still. Stops whose names would touch are
one stop there: the place the trip was longest at.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import starmap
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from staticmap import CircleMarker

from immich_memories.processing.map_move_timing import StillMapTiming
from immich_memories.route_map.words import credit_lines, write

from .kernel_text import TitleTextRenderer
from .map_animation import land_at_rest
from .map_colours import MapInk, hex_of
from .map_pins import Pin, PinSpot, draw_spots, name_beside, touch
from .map_tiles import SATELLITE_URL, CachedStaticMap, tile_cache
from .renderer_kernels import KernelTitleConfig
from .trip_stops import Stay

Place = tuple[float, float]
# Pixels that stay free around a stop at the edge.
_AROUND_STOPS = 20
# The film's first frames come out of its fade colour for so long.
_FADES_IN_SECONDS = 0.8


@dataclass(frozen=True)
class StillMap:
    """The land, and the stops to put on it."""

    land: NDArray[np.uint8]
    spots: Sequence[PinSpot]
    ink: MapInk

    def with_stops(self, shown: Sequence[float]) -> NDArray[np.uint8]:
        """The land with so much of each stop on it."""
        stops = list(zip(self.spots, shown, strict=True))
        return draw_spots(self.land.copy(), stops, self.ink)

    def frames(
        self, title: str, timing: StillMapTiming, fps: float, fade_color: str | None
    ) -> Iterator[bytes]:
        """The map's frames, in the title's letters, out of a colour when the film opens on one."""
        high, wide = self.land.shape[:2]
        letters = TitleTextRenderer(
            KernelTitleConfig(
                width=wide,
                height=high,
                duration=timing.title_seconds,
                text_color=hex_of(self.ink.letters),
                rim_color=hex_of(self.ink.around),
                title_size_ratio=0.135 * min(wide, high) / high,
                font_family="Outfit",
            )
        )
        dip = 0.0 if fade_color == "black" else 255.0
        fades_in = _FADES_IN_SECONDS if fade_color else 0.0
        stood: tuple[list[float], bytes] | None = None
        for number in range(int(timing.seconds * fps)):
            at = number / fps
            shown = [timing.shown(place, at) for place in range(len(self.spots))]
            if stood and at >= timing.title_seconds and shown == stood[0]:
                yield stood[1]
                continue
            frame = self.with_stops(shown)
            if at < timing.title_seconds:
                frame = letters.over(frame, at, title)
            if at < fades_in:
                share = (1 - at / fades_in) ** 2
                frame = np.rint(frame + (dip - frame) * share).astype(np.uint8)
            stood = shown, frame.tobytes()
            yield stood[1]


class _Frame:
    """The closest view with every stop in it, on a frame this large."""

    def __init__(self, stops: Sequence[Place], size: tuple[int, int]) -> None:
        tiles = CachedStaticMap(*size, url_template=SATELLITE_URL)
        for lat, lon in stops:
            tiles.add_marker(CircleMarker((lon, lat), "white", _AROUND_STOPS))
        zoom = tiles._calculate_zoom()
        west, south, east, north = tiles.determine_extent(zoom=zoom)
        self.size = size
        self.middle = _world((south + north) / 2, (west + east) / 2)
        self.scale = 2.0**zoom

    def spot(self, stop: Place, name: str) -> PinSpot:
        (x, y), (wide, high) = _world(*stop), self.size
        at = (
            wide / 2 + (x - self.middle[0]) * self.scale,
            high / 2 + (y - self.middle[1]) * self.scale,
        )
        return name_beside(Pin(*stop, name), at, self.size)


def _world(lat: float, lon: float) -> tuple[float, float]:
    """A place on the map's square at its furthest zoom."""
    north = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0
    return (lon + 180.0) / 360.0 * 256.0, north * 256.0


def main_stops(
    stops: Sequence[Place], names: Sequence[str], stays: Sequence[Stay], size: tuple[int, int]
) -> list[tuple[int, ...]]:
    """The stops with room for their names, each followed by those that would touch it: the place
    the trip was longest at stands for the ones around it."""
    frame = _Frame(stops, size)
    spots = list(starmap(frame.spot, zip(stops, names, strict=True)))
    seconds: defaultdict[str, float] = defaultdict(float)
    shots: defaultdict[str, int] = defaultdict(int)
    for name, stay in zip(names, stays, strict=True):
        seconds[name] += stay.seconds
        shots[name] += stay.shots

    def longest(stop: int) -> tuple[float, int, float, int]:
        name = names[stop]
        return -seconds[name], -shots[name], -stays[stop].seconds, stop

    kept: dict[int, list[int]] = {}
    for stop in sorted(range(len(stops)), key=longest):
        beside = (one for one in kept if touch(spots[one].box, spots[stop].box))
        kept.setdefault(next(beside, stop), []).append(stop)
    return [tuple(group) for group in kept.values()]


def still_map(
    stops: Sequence[Place],
    names: Sequence[str],
    size: tuple[int, int],
    ground: Path | None,
    shown: Sequence[int] | None = None,
) -> StillMap:
    """The land around all stops on paper, and where those `shown` stand on it."""
    view = _Frame(stops, size)
    here = (*view.middle, size[0] / view.scale)
    tile_cache.release()
    try:
        frame, credit, ink = land_at_rest(here, size, ground)
    finally:
        # A host that failed this map is asked again for the next one.
        tile_cache.release()
    spots = [
        view.spot(stops[stop], names[stop] if stop < len(names) else "")
        for stop in (range(len(stops)) if shown is None else shown)
    ]
    write(frame, [(line, 1.0) for line in credit_lines(credit, size)], ink)
    return StillMap(frame, spots, ink)
