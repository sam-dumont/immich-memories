"""Draw the route, pins and words on a view of the land."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from PIL import Image

from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.words import Corner, credit_lines, in_corner, write

from .map_colours import MapInk
from .map_flight import ViewInterp, geo_to_screen, to_world, view_at
from .map_look import ON_PAPER
from .map_pins import Pin, draw_spots, spot_of
from .map_relief import Relief
from .map_renderer import overlay_composite
from .map_tiles import PICTURE_CREDIT, tile_cache
from .map_way import Floats, MapWay

# The share of the way over which a place on it comes up.
_COMES_UP = 0.03


@dataclass
class FlyConfig:
    """Animation state: interpolators, pins, overlay, dimensions."""

    interps: list[ViewInterp] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    title_overlay: Image.Image | None = None
    width: int = 1920
    height: int = 1080
    dest_zoom: float = 9.0  # zoom level at destination (pins reference size)
    # Graphics drawn straight onto the tiles, so they need the HDR ceiling (#506)
    ink: MapInk = ON_PAPER
    # What was really travelled: it grows behind the point.
    way: MapWay | None = None
    relief: Relief | None = None
    # The same for all of the flight, coarser: what it flies over before it comes down.
    below: Relief | None = None
    # What the map says once the point has arrived, in the quietest corner, and what goes with
    # the point: the words for a share of the way.
    totals: Sequence[str] = ()
    going: Callable[[float], str] | None = None
    corner: Corner = (False, False)


class Beat(NamedTuple):
    """A frame of a map: how far the flight is, how much of the way is drawn (None: as far as the
    camera is), and how much shows of the title and of the totals."""

    flight: float
    way: float | None
    title: float
    told: float = 0.0


def _draw_way(
    frame: Pixels,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    cfg: FlyConfig,
    share: float | None = None,
) -> None:
    """The recorded way under the pins, up to this share of it or as far as the camera is."""
    if cfg.way is None:
        return
    camera, scale = to_world(cam_lat, cam_lon), 2.0**zoom

    def to_pixels(latitudes: Floats, longitudes: Floats) -> tuple[Floats, Floats]:
        east = (longitudes + 180.0) / 360.0 * 256.0
        north = np.arcsinh(np.tan(np.radians(np.clip(latitudes, -85.0, 85.0))))
        south = (1.0 - north / math.pi) / 2.0 * 256.0
        return (
            cfg.width / 2 + (east - camera[0]) * scale,
            cfg.height / 2 + (south - camera[1]) * scale,
        )

    if share is None:
        share = _travelled(cfg.way, camera, cfg)
    cfg.way.draw(frame, to_pixels, share, ink=cfg.ink)


def _travelled(way: MapWay, camera: tuple[float, float], cfg: FlyConfig) -> float:
    """The share of the way behind a point that goes with the camera."""
    left = math.dist(camera, cfg.interps[-1](1.0)[:2])
    whole = _flight_with_the_way(way, cfg)
    return min(1.0, max(0.0, 1.0 - left / whole)) if whole > 0 else 1.0


def _flight_with_the_way(way: MapWay, cfg: FlyConfig) -> float:
    """How far the camera still flies once the way's start is in sight, in world pixels."""
    east, south = to_world(*way.start)
    fly = cfg.interps[0]
    landed = fly(1.0)[:2]
    for x, y, wide in map(fly, np.linspace(0.0, 1.0, 101).tolist()):
        if abs(east - x) < wide / 2 and abs(south - y) < wide * cfg.height / cfg.width / 2:
            return math.dist((x, y), landed)
    return 0.0


def draw_pins(
    frame: Pixels,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    cfg: FlyConfig,
    progress: float = 1.0,
    share: float | None = None,
) -> None:
    """The places and their names, near the landing's zoom. With a way, each as the point gets
    there: a map doesn't tell where it goes next."""
    pin_alpha = max(0.0, min(1.0, (zoom - cfg.dest_zoom + 2.5) / 2.5))
    if not cfg.pins or pin_alpha < 0.05:
        return
    size, way = (cfg.width, cfg.height), cfg.way
    if way is not None and share is None:
        share = _travelled(way, to_world(cam_lat, cam_lon), cfg)

    def come(pin: Pin) -> float:
        if way is None or share is None:
            return 1.0
        since = min(way.reached((pin.lat, pin.lon)), 1.0 - _COMES_UP)
        return min(1.0, max(0.0, (share - since) / _COMES_UP))

    spots = [
        (
            spot_of(pin, geo_to_screen(pin.lat, pin.lon, cam_lat, cam_lon, zoom, *size), size),
            pin_alpha * pin.share(progress) * come(pin),
        )
        for pin in cfg.pins
    ]
    draw_spots(frame, spots, cfg.ink)


def drawn_on(ground: Image.Image, beat: Beat, cfg: FlyConfig) -> Image.Image:
    """A frame: the way so far, the places it has come to, and the words."""
    view = view_at(beat.flight, cfg.interps, len(cfg.interps), cfg.width)
    pixels = np.array(ground.convert("RGB"))
    _draw_way(pixels, *view, cfg, beat.way)
    draw_pins(pixels, *view, cfg, beat.flight, beat.way)
    size = cfg.width, cfg.height
    words = [(line, 1.0) for line in credit_lines(credit_of(cfg), size, cfg.corner)]
    counts = cfg.going is not None and beat.way is not None and bool(cfg.totals)
    lines = in_corner(cfg.totals, size, cfg.corner)
    words += [(line, beat.told) for line in (lines[1:] if counts else lines)]
    if counts and cfg.going is not None and beat.way:
        # It runs up to the first of the totals and stays there, in the same place.
        so_far = in_corner((cfg.going(beat.way), *cfg.totals[1:]), size, cfg.corner)
        words.append((so_far[0], min(1.0, beat.way / _COMES_UP)))
    write(pixels, words, cfg.ink)
    frame = Image.fromarray(pixels)
    if cfg.title_overlay is not None and beat.title > 0.01:
        frame = overlay_composite(frame, cfg.title_overlay, beat.title)
    return frame


def credit_of(cfg: FlyConfig) -> str:
    """Whose pictures and heights are on the map; nobody's on one without them."""
    named = PICTURE_CREDIT if len(tile_cache) else "", cfg.relief.credit if cfg.relief else ""
    return " · ".join(filter(None, named))
