"""Reads parts of a large TIFF over HTTP: only its index and the tiles somebody asks for.

This is for the "cloud-optimised" files public map data comes in: tiled, deflated, with smaller
versions of the picture in the same file, and in degrees. Anything else is refused.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

import numpy as np

__all__ = ["Level", "RemoteTiff", "UnknownTiff"]

_Parsed = TypeVar("_Parsed")


class Read(Protocol):
    """Reads `size` bytes of the file from `start`, fewer where it ends, and hands on what `parse`
    makes of them. `parse` raises a ValueError for bytes that are damaged."""

    def __call__(self, parse: Callable[[bytes], _Parsed], start: int, size: int) -> _Parsed: ...


_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 12: 8, 16: 8}
_LETTERS = {1: "B", 3: "H", 4: "I", 12: "d", 16: "Q"}
_FIRST_READ = 65_536
# A file that says otherwise is damaged, or not one of these.
_MOST_LEVELS = 16
_MOST_VALUES = 4_000_000
_LARGEST_TILE = 4096

_WIDTH, _HEIGHT, _BITS, _COMPRESSION, _BANDS = 256, 257, 258, 259, 277
_LAYOUT, _PREDICTOR, _TILE_WIDTH, _TILE_HEIGHT = 284, 317, 322, 323
_OFFSETS, _COUNTS, _CELL, _CORNER = 324, 325, 33550, 33922


class UnknownTiff(ValueError):
    """The file isn't one this reader knows."""


@dataclass(frozen=True)
class Level:
    """One size of the picture. `cell` is how many degrees a pixel covers."""

    width: int
    height: int
    tile: int
    bands: int
    bits: int
    differences: bool
    cell: float
    offsets: tuple[int, ...] = field(repr=False)
    counts: tuple[int, ...] = field(repr=False)

    @property
    def columns(self) -> int:
        return -(-self.width // self.tile)

    @property
    def rows(self) -> int:
        return -(-self.height // self.tile)

    def bytes_of(self, column: int, row: int) -> int:
        return self.counts[row * self.columns + column]


class RemoteTiff:
    """`west` and `north` are the degrees of the picture's top left corner."""

    def __init__(self, read: Read) -> None:
        self._read = read
        self.west, self.north, self.levels = read(self._index, 0, _FIRST_READ)

    def _index(self, head: bytes) -> tuple[float, float, tuple[Level, ...]]:
        order = {b"II*\0": "<", b"MM\0*": ">"}.get(head[:4])
        if order is None:
            raise UnknownTiff("Not a TIFF this app reads")
        self._order = order
        tables = self._tables(head)
        try:
            west, north = tables[0][_CORNER][3:5]
            across = tables[0][_CELL][0]
            first = tables[0][_WIDTH][0]
            levels = tuple(_level(table, across * first / table[_WIDTH][0]) for table in tables)
        except (KeyError, IndexError, ValueError, ZeroDivisionError) as error:
            raise UnknownTiff("A TIFF without tiles or a place") from error
        return west, north, levels

    def _tables(self, head: bytes) -> list[Mapping[int, tuple]]:
        tables: list[Mapping[int, tuple]] = []
        at = self._number("I", head, 4)
        while at:
            if len(tables) == _MOST_LEVELS:
                raise UnknownTiff("A TIFF with too many pictures")
            count = self._number("H", head, at)
            table = {}
            for entry in range(at + 2, at + 2 + 12 * count, 12):
                tag, kind = self._number("H", head, entry), self._number("H", head, entry + 2)
                if kind in _LETTERS:
                    table[tag] = self._values(head, entry, kind)
            tables.append(table)
            at = self._number("I", head, at + 2 + 12 * count)
        if not tables:
            raise UnknownTiff("A TIFF without a picture")
        return tables

    def _values(self, head: bytes, entry: int, kind: int) -> tuple:
        count = self._number("I", head, entry + 4)
        if count > _MOST_VALUES:
            raise UnknownTiff("A TIFF with a list that is too long")
        size = count * _SIZES[kind]
        at = entry + 8 if size <= 4 else self._number("I", head, entry + 8)

        def unpacked(raw: bytes) -> tuple:
            if len(raw) != size:
                raise UnknownTiff("A TIFF that ends too early")
            return struct.unpack(f"{self._order}{count}{_LETTERS[kind]}", raw)

        if at + size <= len(head):
            return unpacked(head[at : at + size])
        return self._read(unpacked, at, size)

    def _number(self, letter: str, raw: bytes, at: int) -> int:
        try:
            return struct.unpack_from(self._order + letter, raw, at)[0]
        except struct.error as error:
            raise UnknownTiff("A TIFF whose index lies elsewhere") from error

    def tile(self, level: int, column: int, row: int) -> np.ndarray:
        """One tile's pixels: rows, columns, bands. Zero where the file has nothing."""
        this = self.levels[level]
        shape = (this.tile, this.tile, this.bands)
        kind = np.dtype("u1" if this.bits == 8 else f"{self._order}u2")
        size = this.bytes_of(column, row)
        if not size:
            return np.zeros(shape, kind)
        wanted = this.tile**2 * this.bands * kind.itemsize

        def pixels(packed: bytes) -> np.ndarray:
            try:
                # Never more than a tile holds, whatever the file says.
                raw = zlib.decompressobj().decompress(packed, wanted)
            except zlib.error as error:
                raise UnknownTiff("A tile that is damaged") from error
            if len(raw) != wanted:
                raise UnknownTiff("A tile that is damaged")
            return np.frombuffer(raw, kind).reshape(shape)

        found = self._read(pixels, this.offsets[row * this.columns + column], size)
        if this.differences:
            return np.cumsum(found, axis=1, dtype=found.dtype)
        return found


def _level(table: Mapping[int, tuple], cell: float) -> Level:
    known = (
        table[_COMPRESSION][0] in {8, 32946}
        and table[_TILE_WIDTH] == table[_TILE_HEIGHT]
        and 0 < table[_TILE_WIDTH][0] <= _LARGEST_TILE
        and table.get(_LAYOUT, (1,))[0] == 1
        and table.get(_PREDICTOR, (1,))[0] in {1, 2}
        and table[_BITS][0] in {8, 16}
    )
    if not known:
        raise UnknownTiff("A TIFF packed in another way")
    return Level(
        table[_WIDTH][0],
        table[_HEIGHT][0],
        table[_TILE_WIDTH][0],
        table.get(_BANDS, (1,))[0],
        table[_BITS][0],
        table.get(_PREDICTOR, (1,))[0] == 2,
        cell,
        table[_OFFSETS],
        table[_COUNTS],
    )
