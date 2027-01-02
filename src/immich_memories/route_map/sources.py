"""The country under a map, from open map data: heights, what grows there, and its grain.

Asked for only when the owner allows map tiles, and only for whole tiles, never for a position.
What comes back is kept in the cache, the oldest leaving first, so a film made again asks for
nothing. Each tile is fetched as fine as the planned cameras can see it and no finer.

Whatever goes wrong, or takes longer than a film should wait, ends in `NoGround`: a trip's map is
then drawn without any of it, and a route map not at all.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as TooLate
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from itertools import islice
from pathlib import Path
from typing import NamedTuple, TypeVar

import cv2
import httpx
import numpy as np
from numpy.typing import NDArray

from immich_memories.cache.disk_budget import evict_to_budget
from immich_memories.config.models.network import (
    GROUND_HEIGHTS_HOST,
    GROUND_LAND_HOSTS,
    MAP_TILE_HOST,
)
from immich_memories.route_map.close_up import Blocks
from immich_memories.route_map.plane import Box, Floats32, Grid, Plane
from immich_memories.route_map.satellite import LUMA
from immich_memories.route_map.terrain import ClosePictures, Surface
from immich_memories.route_map.tiff import RemoteTiff, UnknownTiff
from immich_memories.route_map.view import Spots
from immich_memories.tracks.line import EARTH_RADIUS_M, Floats

__all__ = [
    "CACHE_BYTES",
    "CREDIT",
    "HEIGHTS_CREDIT",
    "GroundStore",
    "HostFailed",
    "NoGround",
    "coarse_heights",
    "heights_and_land",
    "picture_metres",
    "surface_of",
]

logger = logging.getLogger(__name__)

# On the film for as long as the map is; the docs have the whole list of whom the heights are from.
HEIGHTS_CREDIT = "Terrain Tiles"
CREDIT = (
    "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) "
    f"processed by ESA WorldCover consortium · {HEIGHTS_CREDIT}"
)
CACHE_BYTES = 1_000_000_000
# One film's maps wait for their ground this long in all, and for one answer this long.
_PATIENCE_S = 60.0
_ANSWER_S = 10.0
_AT_ONCE = 6
_WAITING = 2 * _AT_ONCE
_ATTEMPTS = 2
_LARGEST_ANSWER = 16_000_000

_HEIGHTS = f"https://{GROUND_HEIGHTS_HOST}/elevation-tiles-prod/terrarium/{{z}}/{{x}}/{{y}}.png"
_LAND = f"https://{GROUND_LAND_HOSTS[0]}/v200/2021/map/ESA_WorldCover_10m_2021_v200_{{at}}_Map.tif"
_GREY = (
    f"https://{GROUND_LAND_HOSTS[1]}/rgbnir/2021/{{row}}/"
    "ESA_WorldCover_10m_2021_v200_{at}_S2RGBNIR.tif"
)
_PICTURE = (
    f"https://{MAP_TILE_HOST}/ArcGIS/rest/services/World_Imagery/MapServer/tile/{{z}}/{{y}}/{{x}}"
)
_LAND_DEGREES, _GREY_DEGREES = 3, 1
# More pieces of the land cover than this take longer than a map may wait for its ground.
_MANY_PIECES = 60
# The sea lies lower than any polder, and its class in the land cover.
_SEA_BELOW, _WATER = -8.0, 80

_TILE = 256
# The data under the heights is about 30 metres apart: a closer zoom only costs more.
_FINEST_ZOOM, _COARSEST_ZOOM, _FIRST_ZOOM = 13, 3, 9
# Metres a pixel of the land's finest level covers, and the level that is fetched everywhere.
_LAND_CELL_M = 9.28
_BASE_LEVEL = 3
# A tile is worth being finer when it fills this much of some frame.
_WORTH = 0.003
# The satellite picture is most of the download and only gives the ground its grain: one level
# coarser halves it, and a film's frames stay what they were.
_GREY_WORTH, _GREY_COARSER = 0.01, 1

_Asked = TypeVar("_Asked")
_Got = TypeVar("_Got")
_Parsed = TypeVar("_Parsed")


class NoGround(Exception):
    """The country can't be had, or not in time. It never says where."""


class HostFailed(NoGround):
    """A host doesn't answer, or too slowly: the next film needn't try at once."""


class _Missing(Exception):
    """The file doesn't exist: open sea has none."""


class GroundStore:
    """Answers from the hosts, each kept as a file named by a digest of what was asked."""

    def __init__(
        self,
        folder: Path,
        *,
        client: httpx.Client | None = None,
        patience: float = _PATIENCE_S,
        most_bytes: int = CACHE_BYTES,
    ) -> None:
        self._folder = folder
        self._client = client or httpx.Client(
            headers={"User-Agent": "immich-memories"}, timeout=_ANSWER_S
        )
        self._started = time.time()
        self._until = time.monotonic() + patience
        self._most = most_bytes
        self.fetched_bytes = 0

    def __enter__(self) -> GroundStore:
        self._folder.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()
        evict_to_budget(self._folder, max_bytes=self._most, run_started_at=self._started)

    def read(
        self,
        url: str,
        parse: Callable[[bytes], _Parsed],
        start: int = 0,
        size: int | None = None,
    ) -> _Parsed:
        """What `parse` makes of a file, or of `size` bytes of it from `start`; fewer where it ends.

        Only what can be parsed is kept. A kept piece that no longer can is dropped and asked for
        once more."""
        name = hashlib.sha256(f"{url}|{start}|{size}".encode()).hexdigest()
        kept = self._folder / name
        try:
            parsed = parse(kept.read_bytes())
        except FileNotFoundError:
            pass
        except (OSError, ValueError, cv2.error):
            logger.debug("A kept piece of ground can't be read; it is asked for again")
            with suppress(OSError):
                kept.unlink()
        else:
            with suppress(OSError):
                os.utime(kept)
            return parsed
        content = self._asked(url, start, size)
        self.fetched_bytes += len(content)
        try:
            parsed = parse(content)
        except (ValueError, cv2.error) as error:
            raise NoGround("The ground can't be read") from error
        # Written whole or not at all: another film may be reading.
        part = self._folder / f"{name}.{os.getpid()}.partial"
        try:
            part.write_bytes(content)
            part.replace(kept)
        except OSError:
            logger.debug("A piece of ground could not be kept", exc_info=True)
        return parsed

    def _asked(self, url: str, start: int, size: int | None) -> bytes:
        for _ in range(_ATTEMPTS):
            if time.monotonic() > self._until:
                raise HostFailed("The ground takes too long")
            with suppress(httpx.HTTPError):
                if (body := self._answer(url, start, size)) is not None:
                    return body
        raise HostFailed("A host of the ground doesn't answer")

    def _answer(self, url: str, start: int, size: int | None) -> bytes | None:
        """What one request brings, None for a host that is busy."""
        headers = {} if size is None else {"Range": f"bytes={start}-{start + size - 1}"}
        with self._client.stream("GET", url, headers=headers) as answer:
            if answer.status_code == 404:
                raise _Missing
            if answer.status_code != (200 if size is None else 206):
                return None
            return self._body(answer, _LARGEST_ANSWER if size is None else size)

    def _body(self, answer: httpx.Response, most: int) -> bytes:
        body = bytearray()
        for part in answer.iter_bytes():
            body += part
            if len(body) > most:
                raise NoGround("A piece of ground is too large")
            if time.monotonic() > self._until:
                raise HostFailed("The ground takes too long")
        return bytes(body)

    def all(
        self, work: Callable[[_Asked], _Got], of: Iterable[_Asked], *, share: float = 1.0
    ) -> Iterator[_Got]:
        """The work for each, in order, a few at once and few waiting, within this share of the
        time that is left. A map's tiles together are far larger than the map."""
        now = time.monotonic()
        until = now + share * (self._until - now)
        pool = ThreadPoolExecutor(_AT_ONCE, thread_name_prefix="ground")
        coming: deque[Future[_Got]] = deque()
        asked = iter(of)
        try:
            while True:
                more = islice(asked, _WAITING - len(coming))
                coming.extend(pool.submit(work, one) for one in more)
                if not coming:
                    return
                yield coming.popleft().result(timeout=max(0.0, until - time.monotonic()))
        except TooLate as error:
            raise HostFailed("The ground takes too long") from error
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class _Degrees:
    """A grid's columns and rows in degrees, and as shares of the world from its top left."""

    longitudes: Floats
    latitudes: Floats
    across: Floats
    down: Floats

    @classmethod
    def of(cls, plane: Plane, x: Floats, y: Floats) -> _Degrees:
        across, down = x / plane.world + plane.x0, y / plane.world + plane.y0
        return cls(_longitude(across), _latitude(down), across, down)


def _longitude(across: Floats) -> Floats:
    return across * 360 - 180


def _latitude(down: Floats) -> Floats:
    return np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * down))))


def surface_of(
    store: GroundStore,
    plane: Plane,
    grid: Grid,
    spots: Sequence[Spots],
    blocks: Blocks | None = None,
) -> Surface:
    """What the sources know of a grid, as fine as the cameras that see these spots need it, and
    finer still in the `blocks` they come close to."""
    try:
        at = _Degrees.of(plane, grid.x(), grid.y())
        seen = [
            _SeenFrom(_Degrees.of(plane, spot.x, spot.y), spot.covers, spot.share) for spot in spots
        ]
        heights = _heights(store, at, _height_tiles(plane, at, seen))
        land = _from_tiffs(store, at, seen, _LAND, _LAND_DEGREES, nearest=True).astype(np.uint8)
        grey = _from_tiffs(store, at, seen, _GREY, _GREY_DEGREES, nearest=False)
    except (UnknownTiff, OSError, cv2.error, MemoryError) as error:
        raise NoGround("The ground can't be read") from error
    land[land == 0] = _WATER
    fine = _fine(store, plane, grid, seen)
    close = _close(store, plane, blocks) if blocks and fine is not None else None
    return Surface(heights, land, np.rint(grey, out=grey).astype(np.uint8), fine, close)


_PICTURE_ZOOM = 17


def picture_metres(plane: Plane) -> float:
    """The metres a pixel of the finer picture covers where the map is, at its finest."""
    return plane.world / _TILE / 2**_PICTURE_ZOOM


# The finer picture is fetched for grids whose cells still tell what it is for: a street block.
_FINE_CELL_M, _FINE_MOST_TILES = 15.0, 400


def _fine(
    store: GroundStore, plane: Plane, grid: Grid, seen: Sequence[_SeenFrom]
) -> np.ndarray | None:
    """How bright the ground is in the satellite picture the trip maps use, where a camera is
    close enough to tell. Without it, the composite alone gives the ground its grain."""
    if grid.cell > _FINE_CELL_M:
        return None
    at = _Degrees.of(plane, grid.x(), grid.y())
    zoom = _picture_zoom(plane, grid.cell)
    count = 2**zoom
    wanted: set[tuple[int, int]] = set()
    for view in seen:
        # On a tilted map a pixel on the horizon can cover several foreground cells.
        near = view.covers <= _FINE_CELL_M
        places = np.stack([view.at.across[near], view.at.down[near]]) * count
        wanted.update((column, row) for column, row in _worth_it(places, view.share, 0.0006))
    if not wanted or len(wanted) > _FINE_MOST_TILES:
        return None
    fine = np.zeros((grid.rows, grid.columns), np.float32)

    def fetched(tile: tuple[int, int]) -> tuple[tuple[int, int], np.ndarray]:
        return tile, store.read(_PICTURE.format(z=zoom, x=tile[0], y=tile[1]), _brightness_in)

    try:
        for (column, row), tile in store.all(fetched, sorted(wanted)):
            _lay(fine, tile, at.across * count - column, at.down * count - row, nearest=False)
    except (NoGround, _Missing):
        logger.info("A route map goes without the finer satellite picture")
        return None
    return np.rint(fine, out=fine).astype(np.uint8)


def _picture_zoom(plane: Plane, cell: float) -> int:
    return min(_PICTURE_ZOOM, math.ceil(math.log2(plane.world / _TILE / cell) - 0.35))


def _close(store: GroundStore, plane: Plane, blocks: Blocks) -> ClosePictures | None:
    """The finest picture of the blocks, None where it can't be had: the map alone has to do."""
    parts = [(part, blocks.grid_of(part)) for part in blocks.parts()]
    zooms = [_picture_zoom(plane, grid.cell) for _, grid in parts]
    wanted = [
        _tiles_in(plane, blocks.boxes(part), zoom)
        for (part, _), zoom in zip(parts, zooms, strict=True)
    ]

    def fetched(tile: _Tile) -> tuple[_Tile, NDArray[np.uint8]]:
        zoom, column, row = tile
        picture = store.read(_PICTURE.format(z=zoom, x=column, y=row), _brightness_in)
        return tile, np.rint(picture).astype(np.uint8)

    try:
        every = sorted(set().union(*wanted))
        # The film's other maps need their ground more than this one needs to be finer.
        tiles = dict(store.all(fetched, every, share=0.5))
    except (NoGround, _Missing):
        logger.info("A route map goes without the finest satellite picture")
        return None
    pictures = []
    for (part, grid), zoom, some in zip(parts, zooms, wanted, strict=True):
        at, count = _Degrees.of(plane, grid.x(), grid.y()), 2**zoom
        picture = np.zeros((grid.rows, grid.columns), np.uint8)
        for tile in some:
            across, down = at.across * count - tile[1], at.down * count - tile[2]
            _lay(picture, tiles[tile], across, down, nearest=False)
        pictures.append((part, picture))
    return ClosePictures(blocks, pictures)


def _tiles_in(plane: Plane, boxes: Iterable[Box], zoom: int) -> set[_Tile]:
    """The tiles of a zoom that lie over these boxes."""
    count = 2**zoom
    tiles = set()
    for left, top, right, bottom in boxes:
        first, last = (int((x / plane.world + plane.x0) * count) for x in (left, right))
        north, south = (int((y / plane.world + plane.y0) * count) for y in (top, bottom))
        tiles |= {(zoom, x, y) for x in range(first, last + 1) for y in range(north, south + 1)}
    return tiles


def _brightness_in(raw: bytes) -> np.ndarray:
    picture = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if picture is None or picture.shape[:2] != (_TILE, _TILE):
        raise ValueError("A tile of the picture is damaged")
    return np.maximum(picture[..., ::-1].astype(np.float32) @ LUMA, 1.0)


def coarse_heights(store: GroundStore, plane: Plane, grid: Grid) -> Floats32:
    """Rough heights for a whole area from a handful of tiles: enough to plan a camera with."""
    at = _Degrees.of(plane, grid.x(), grid.y())
    try:
        return _heights(store, at, _tiles_over(at, _FIRST_ZOOM))
    except (OSError, cv2.error) as error:
        raise NoGround("The ground can't be read") from error


def heights_and_land(
    store: GroundStore, plane: Plane, grid: Grid
) -> tuple[Floats32, NDArray[np.uint8], bool]:
    """The heights and the classes of the land on a grid, no finer than its cells: what a map
    seen from straight above needs, and whether the classes are all there. An area as large as
    several countries only has its sea, from the heights: the rest comes in hundreds of pieces,
    for woods nobody can make out from there."""
    across, down = np.meshgrid(
        grid.x()[:: max(1, grid.columns // 240)], grid.y()[:: max(1, grid.rows // 160)]
    )
    try:
        at = _Degrees.of(plane, grid.x(), grid.y())
        spots = _Degrees.of(plane, across.ravel(), down.ravel())
        seen = [_SeenFrom(spots, np.full(across.size, grid.cell), 1 / across.size)]
        heights = _heights(store, at, _height_tiles(plane, at, seen), sea=True)
        if _land_pieces(at) > _MANY_PIECES:
            nothing = np.zeros_like(heights, np.uint8)
            return np.maximum(heights, 0), _with_the_sea(nothing, heights), False
        land = _from_tiffs(store, at, seen, _LAND, _LAND_DEGREES, nearest=True).astype(np.uint8)
    except (UnknownTiff, OSError, cv2.error, MemoryError) as error:
        raise NoGround("The ground can't be read") from error
    return np.maximum(heights, 0), _with_the_sea(land, heights), True


def _with_the_sea(land: NDArray[np.uint8], heights: Floats32) -> NDArray[np.uint8]:
    """The land cover has no pieces far out at sea."""
    return np.where((land == 0) & (heights < _SEA_BELOW), np.uint8(_WATER), land)


def _land_pieces(at: _Degrees) -> float:
    wide = float(at.across[-1] - at.across[0]) * 360
    south, north = (
        math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * float(at.down[row])))))
        for row in (-1, 0)
    )
    return wide * abs(north - south) / _LAND_DEGREES**2


class _SeenFrom(NamedTuple):
    at: _Degrees
    covers: Floats
    share: float


_Tile = tuple[int, int, int]


def _tiles_over(at: _Degrees, zoom: int) -> set[_Tile]:
    count = 2**zoom
    columns = range(int(at.across[0] * count), int(at.across[-1] * count) + 1)
    rows = range(int(at.down[0] * count), int(at.down[-1] * count) + 1)
    return {(zoom, column, row) for column in columns for row in rows}


def _height_tiles(plane: Plane, at: _Degrees, seen: Sequence[_SeenFrom]) -> set[_Tile]:
    """Rough ones everywhere, finer ones where a camera is close enough to tell."""
    metres = 2 * math.pi * EARTH_RADIUS_M / _TILE
    wide = float(at.across[-1] - at.across[0])
    # About four tiles across the area.
    base = min(_FIRST_ZOOM, max(_COARSEST_ZOOM, math.floor(math.log2(4 / max(wide, 1e-6)))))
    wanted = _tiles_over(at, base)
    scale = plane.world / (2 * math.pi * EARTH_RADIUS_M)
    for view in seen:
        zooms = np.ceil(np.log2(metres * scale / np.maximum(view.covers, 1)))
        zooms = np.clip(zooms, base, _FINEST_ZOOM)
        for zoom in range(base + 1, _FINEST_ZOOM + 1):
            near = zooms >= zoom
            places = np.stack([view.at.across[near], view.at.down[near]]) * 2**zoom
            wanted |= {(zoom, *tile) for tile in _worth_it(places, view.share)}
    return wanted


def _worth_it(places: Floats, share: float, worth: float = _WORTH) -> Iterator[tuple[int, int]]:
    if not places.size:
        return
    column, row = np.floor(places).astype(np.int64)
    # One number for each tile is sorted many times as fast as two.
    first, wide = int(column.min()), int(np.ptp(column)) + 1
    tiles, count = np.unique(row * wide + column - first, return_counts=True)
    rows, columns = np.divmod(tiles[count * share > worth], wide)
    yield from zip((columns + first).tolist(), rows.tolist(), strict=True)


def _heights_in(raw: bytes) -> np.ndarray:
    picture = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if picture is None or picture.shape[:2] != (_TILE, _TILE):
        raise ValueError("A tile of heights is damaged")
    blue, green, red = np.moveaxis(picture.astype(np.float32), 2, 0)
    return red * 256 + green + blue / 256 - 32768


def _heights(store: GroundStore, at: _Degrees, tiles: set[_Tile], *, sea: bool = False) -> Floats32:
    """The heights there; flat where the sea is, unless what lies under it is asked for."""

    def fetched(tile: _Tile) -> tuple[_Tile, np.ndarray]:
        zoom, column, row = tile
        return tile, store.read(_HEIGHTS.format(z=zoom, x=column, y=row), _heights_in)

    heights = np.zeros((len(at.down), len(at.across)), np.float32)
    try:
        # Coarse ones first: the finer ones go over them.
        for (zoom, column, row), tile in store.all(fetched, sorted(tiles)):
            size = 2**zoom
            _lay(heights, tile, at.across * size - column, at.down * size - row, nearest=False)
    except _Missing as error:
        raise NoGround("A tile of heights is missing") from error
    return heights if sea else np.asarray(np.maximum(heights, 0, out=heights))


def _lay(out: np.ndarray, tile: np.ndarray, across: Floats, down: Floats, *, nearest: bool) -> None:
    """A tile over the part of the grid it covers; `across` and `down` are shares of the tile."""
    columns = np.flatnonzero((across >= 0) & (across < 1))
    rows = np.flatnonzero((down >= 0) & (down < 1))
    if not len(columns) or not len(rows):
        return
    high, wide = tile.shape[:2]
    u, v = np.meshgrid(
        (across[columns] * wide - 0.5).astype(np.float32),
        (down[rows] * high - 0.5).astype(np.float32),
    )
    how = cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR
    part = cv2.remap(tile, u, v, how, borderMode=cv2.BORDER_REPLICATE)
    out[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1] = part


def _from_tiffs(
    store: GroundStore,
    at: _Degrees,
    seen: Sequence[_SeenFrom],
    url: str,
    degrees: int,
    *,
    nearest: bool,
) -> Floats32:
    """The land's classes, or how bright it is, from the files that lie over the grid."""
    shape = (len(at.latitudes), len(at.longitudes))
    values = np.zeros(shape, np.float32) if nearest else np.zeros((*shape, 3), np.float32)
    jobs: list[tuple[RemoteTiff, int, int, int]] = []

    def opened(address: str) -> RemoteTiff | None:
        try:
            return RemoteTiff(partial(store.read, address))
        except _Missing:
            return None

    for tiff in store.all(opened, _files_over(at, url, degrees)):
        if tiff is not None:
            jobs.extend((tiff, *tile) for tile in _tiff_tiles(tiff, at, seen, fine=nearest))
    # Open sea has no file, and a coast has some: nothing at all says nothing about the land.
    if nearest and not jobs:
        raise NoGround("There is no land file for this area")

    def fetched(job: tuple[RemoteTiff, int, int, int]) -> np.ndarray:
        tile = job[0].tile(*job[1:])
        # The first band is the class; the three first are the ground's colour, kept as the root
        # of how bright it is.
        if nearest:
            return tile[..., 0].astype(np.float32)
        return np.sqrt(np.minimum(tile[..., :3], 9000).astype(np.float32) / 9000) * 255

    jobs.sort(key=lambda job: -job[1])
    tiles = store.all(fetched, jobs)
    for (tiff, level, column, row), tile in zip(jobs, tiles, strict=True):
        this = tiff.levels[level]
        side = this.tile * this.cell
        # A tile at the file's edge goes on past it, with nothing in it.
        inside = tile[: this.height - row * this.tile, : this.width - column * this.tile]
        across = (at.longitudes - tiff.west) / side - column
        down = (tiff.north - at.latitudes) / side - row
        _lay(
            values,
            inside,
            across * this.tile / inside.shape[1],
            down * this.tile / inside.shape[0],
            nearest=nearest,
        )
    return values


def _files_over(at: _Degrees, url: str, degrees: int) -> Iterator[str]:
    def corners(low: float, high: float) -> range:
        return range(math.floor(low / degrees) * degrees, math.floor(high) + 1, degrees)

    for south in corners(float(at.latitudes[-1]), float(at.latitudes[0])):
        for west in corners(float(at.longitudes[0]), float(at.longitudes[-1])):
            row = f"{'N' if south >= 0 else 'S'}{abs(south):02}"
            column = f"{'E' if west >= 0 else 'W'}{abs(west):03}"
            yield url.format(row=row, at=row + column)


def _tiff_tiles(
    tiff: RemoteTiff, at: _Degrees, seen: Sequence[_SeenFrom], *, fine: bool
) -> set[tuple[int, int, int]]:
    """Level, column and row of the tiles to fetch: rough ones over the grid, finer ones where a
    camera is close enough to tell. One that finer ones cover whole is left out."""
    base = min(_BASE_LEVEL, len(tiff.levels) - 1)
    wanted = _whole(tiff, base, at)
    coarser, worth = (0, _WORTH) if fine else (_GREY_COARSER, _GREY_WORTH)
    for level in range(base):
        this = tiff.levels[level]
        side = this.tile * this.cell
        for view in seen:
            near = np.floor(np.log2(np.maximum(view.covers / _LAND_CELL_M, 1))) + coarser <= level
            places = np.stack(
                [
                    (view.at.longitudes[near] - tiff.west) / side,
                    (tiff.north - view.at.latitudes[near]) / side,
                ]
            )
            wanted |= {
                (level, column, row)
                for column, row in _worth_it(places, view.share, worth)
                if 0 <= column < this.columns and 0 <= row < this.rows
            }
    return {tile for tile in wanted if not _covered(tile, wanted)}


def _whole(tiff: RemoteTiff, level: int, at: _Degrees) -> set[tuple[int, int, int]]:
    this = tiff.levels[level]
    side = this.tile * this.cell
    west, east = ((at.longitudes[n] - tiff.west) / side for n in (0, -1))
    north, south = ((tiff.north - at.latitudes[n]) / side for n in (0, -1))
    return {
        (level, column, row)
        for column in range(max(0, math.floor(west)), min(this.columns, math.floor(east) + 1))
        for row in range(max(0, math.floor(north)), min(this.rows, math.floor(south) + 1))
    }


def _covered(tile: tuple[int, int, int], wanted: set[tuple[int, int, int]]) -> bool:
    level, column, row = tile
    return level > 0 and all(
        (level - 1, 2 * column + right, 2 * row + below) in wanted
        for right in (0, 1)
        for below in (0, 1)
    )
