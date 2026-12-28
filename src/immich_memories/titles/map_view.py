"""A satellite view at any zoom, placed exactly: a moving map neither trembles nor changes its
grain at once.

The provider's pictures differ from one whole zoom to the next. A view between two of them is a
mix of both, so the finer one comes up slowly as the camera goes down.
"""

from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from PIL import Image

from .map_colours import NO_TILES_GROUND
from .map_tiles import SATELLITE_URL, CachedStaticMap

logger = logging.getLogger(__name__)

_COARSEST, _FINEST, _TILE = 1, 19, 256
# Pixels around the view, for the filter that shrinks it and for what is off by less than one.
_EDGE = 6


def seen_from_above(lat: float, lon: float, zoom: float, w: int, h: int) -> Image.Image:
    zoom = min(max(zoom, _COARSEST), _FINEST)
    fine = math.ceil(zoom)
    share = zoom - (fine - 1)
    if share > 0.999 or fine == _COARSEST:
        return _cut(_at_level(lat, lon, zoom, fine, w, h), (w, h))
    levels = [_at_level(lat, lon, zoom, level, w, h) for level in (fine - 1, fine)]
    with ThreadPoolExecutor(2) as pool:
        coarser, finer = pool.map(_cut, levels, [(w, h)] * 2)
    return Image.blend(coarser, finer, share)


def tiles_of_view(lat: float, lon: float, zoom: float, w: int, h: int) -> list[str]:
    zoom = min(max(zoom, _COARSEST), _FINEST)
    fine = math.ceil(zoom)
    urls: list[str] = []
    for level in {fine, max(_COARSEST, fine - 1)}:
        tiles, centre, _ = _placed(lat, lon, zoom, level, w, h)
        urls += tiles.tile_urls(centre[0], centre[1], level)
    return urls


def _placed(
    lat: float, lon: float, zoom: float, level: int, w: int, h: int
) -> tuple[CachedStaticMap, tuple[float, float], tuple[float, float, float, float]]:
    """The tiles around a whole pixel of a level, its place, and the view as a box on them."""
    world, much = _TILE * 2**level, 2.0 ** (level - zoom)
    across = (lon + 180) / 360 * world
    down = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * world
    x, y = round(across), round(down)
    half_w, half_h = math.ceil(w * much / 2) + _EDGE, math.ceil(h * much / 2) + _EDGE
    left = half_w + across - x - w * much / 2
    top = half_h + down - y - h * much / 2
    centre = (
        x / world * 360 - 180,
        math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / world)))),
    )
    tiles = CachedStaticMap(2 * half_w, 2 * half_h, url_template=SATELLITE_URL)
    return tiles, centre, (left, top, left + w * much, top + h * much)


class _Level(NamedTuple):
    """The provider's pictures at a whole zoom, and the view as a box on them."""

    picture: Image.Image
    box: tuple[float, float, float, float]


def _cut(level: _Level, size: tuple[int, int]) -> Image.Image:
    return level.picture.resize(size, Image.Resampling.LANCZOS, box=level.box)


def _at_level(lat: float, lon: float, zoom: float, level: int, w: int, h: int) -> _Level:
    tiles, centre, box = _placed(lat, lon, zoom, level, w, h)
    try:
        picture = tiles.render(zoom=level, center=list(centre))
    except Exception as error:  # noqa: BLE001
        # WHY so broad: the tiles come through a third-party HTTP client and a decoder. One plain
        # frame beats a dead render. No coordinates in the line: warnings travel into reports.
        logger.warning("Tile fetch failed at zoom %d: %s", level, type(error).__name__)
        picture = Image.new("RGB", (tiles.width, tiles.height), NO_TILES_GROUND)
    return _Level(picture.convert("RGB"), box)
