"""The ground right in front of a camera, finer than the map's own cells.

A camera that stands low sees as far as the horizon. One even grid over all of that has cells
several pixels wide where the camera is close, so there the ground is cut into blocks, drawn two,
four or eight times as fine: the map as it is, with what the satellite picture shows between its
cells. Made as coarse as the map again, a block is the map, so no seam shows where they end.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.plane import Floats32, Grid
from immich_memories.tracks.line import Floats

__all__ = ["BLOCK", "MARGIN", "Blocks", "CloseUp", "Part", "blocks_for"]

# The map's cells along the side of a block, and how often they are halved at most.
BLOCK, _MOST_HALVED = 32, 3
# Blocks that are drawn together, along a side, and the map's cells around them they are drawn
# with, for what lies next to a cell counts.
_TOGETHER, MARGIN = 4, 3
# A block is kept with a pixel of its neighbours on every side: colours are read between pixels.
_RIM = 1
# OpenCV reads no wider picture.
_WIDEST = 32_000


class Part(NamedTuple):
    """Blocks that are drawn together, and how often the cells of the finest are halved."""

    rows: slice
    columns: slice
    halved: int


@dataclass(frozen=True)
class Blocks:
    """The blocks of a map's grid, and how often the cells of each are halved: 0 where the map is
    fine enough by itself."""

    grid: Grid
    halved: NDArray[np.uint8] = field(repr=False)

    def __bool__(self) -> bool:
        return bool(self.halved.any())

    def parts(self) -> Iterator[Part]:
        high, wide = self.halved.shape
        for top in range(0, high, _TOGETHER):
            for left in range(0, wide, _TOGETHER):
                rows = slice(top, min(top + _TOGETHER, high))
                columns = slice(left, min(left + _TOGETHER, wide))
                if halved := int(self.halved[rows, columns].max()):
                    yield Part(rows, columns, halved)

    def grid_of(self, part: Part) -> Grid:
        """A part's fine cells, with the margin around them."""
        rows, columns, halved = part
        cell = self.grid.cell
        return Grid(
            self.grid.x0 + (columns.start * BLOCK - MARGIN) * cell,
            self.grid.y0 + (rows.start * BLOCK - MARGIN) * cell,
            cell / 2**halved,
            ((columns.stop - columns.start) * BLOCK + 2 * MARGIN) * 2**halved,
            ((rows.stop - rows.start) * BLOCK + 2 * MARGIN) * 2**halved,
        )

    def boxes(self, part: Part) -> Iterator[tuple[float, float, float, float]]:
        """The ground of each block to draw in a part, with its margin."""
        cell = self.grid.cell
        side = (BLOCK + 2 * MARGIN) * cell
        for row, column in np.argwhere(self.halved[part.rows, part.columns]).tolist():
            left = self.grid.x0 + ((part.columns.start + column) * BLOCK - MARGIN) * cell
            top = self.grid.y0 + ((part.rows.start + row) * BLOCK - MARGIN) * cell
            yield left, top, left + side, top + side


def blocks_for(
    grid: Grid, seen: Sequence[tuple[Floats, Floats, Floats]], finest: float, most: int
) -> Blocks:
    """What the cameras come close to. `seen` are places, right and down, and the metres a pixel
    covers there. No cell gets smaller than `finest` metres, and there are no more than `most`:
    of a long way all are a little coarser, rather than some of them none."""
    shape = math.ceil(grid.rows / BLOCK), math.ceil(grid.columns / BLOCK)
    covers = np.full(shape, np.inf)
    for x, y, covered in seen:
        column = np.floor((x - grid.x0) / grid.cell / BLOCK).astype(int)
        row = np.floor((y - grid.y0) / grid.cell / BLOCK).astype(int)
        inside = (column >= 0) & (row >= 0) & (column < shape[1]) & (row < shape[0])
        np.minimum.at(covers, (row[inside], column[inside]), covered[inside])
    # Between two of the looks a camera sees a little more than on either.
    covers = cv2.erode(covers, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_REPLICATE)
    limit = min(_MOST_HALVED, max(0, math.floor(math.log2(grid.cell / finest) + 0.1)))
    # A little coarser than a pixel looks the same: a frame goes from one to the next softly.
    needs = np.log2(grid.cell / covers, where=np.isfinite(covers), out=np.zeros(shape)) - 0.25
    while True:
        halved = np.clip(np.ceil(needs), 0, limit).astype(np.uint8)
        # Each is kept in the coarser ones too.
        if float((4.0**halved)[halved > 0].sum()) * BLOCK**2 * 4 / 3 <= most:
            return Blocks(grid, halved)
        needs -= 0.2


class Sheet(NamedTuple):
    """All blocks of one fineness side by side in one picture, and which of them is where."""

    picture: Pixels
    places: NDArray[np.int32]
    side: int
    across: int

    def corner(self, place: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        down, across = np.divmod(place, self.across)
        return down * self.side + _RIM, across * self.side + _RIM


class CloseUp:
    """The blocks, drawn."""

    def __init__(self, blocks: Blocks) -> None:
        self.blocks = blocks
        self.sheets = [
            _empty(blocks.halved >= halved, BLOCK * 2**halved + 2 * _RIM)
            for halved in range(1, int(blocks.halved.max(initial=0)) + 1)
        ]
        # What `block_at` numbers: as fine as each has it, as the copies of the map are numbered.
        self.finest = -blocks.halved.astype(np.float32).ravel()
        self._moved = [_moves(sheet, halved) for halved, sheet in enumerate(self.sheets, 1)]

    def keep(self, part: Part, picture: Pixels) -> None:
        """A part's blocks from its picture over `Blocks.grid_of`, and the coarser ones."""
        for halved in range(part.halved, 0, -1):
            sheet, scale = self.sheets[halved - 1], 2**halved
            for row, column in np.argwhere(sheet.places[part.rows, part.columns] >= 0).tolist():
                place = sheet.places[part.rows.start + row, part.columns.start + column]
                down, across = (int(at) - _RIM for at in sheet.corner(place))
                top, left = ((at * BLOCK + MARGIN) * scale - _RIM for at in (row, column))
                sheet.picture[down : down + sheet.side, across : across + sheet.side] = picture[
                    top : top + sheet.side, left : left + sheet.side
                ]
            size = (picture.shape[1] // 2, picture.shape[0] // 2)
            picture = np.asarray(cv2.resize(picture, size, interpolation=cv2.INTER_AREA), np.uint8)

    def block_at(self, across: Floats32, down: Floats32) -> NDArray[np.int32]:
        """The number of the block at each place, given in the map's cells, row after row; past the
        edge, the last one."""
        high, wide = self.blocks.halved.shape
        row, column = (
            np.clip(at * np.float32(1 / BLOCK), 0, most - 1, dtype=np.float32).astype(np.int32)
            for at, most in ((down, high), (across, wide))
        )
        row *= wide
        row += column
        return row

    def colours(
        self, halved: int, across: Floats32, down: Floats32, block: NDArray[np.int32]
    ) -> Pixels:
        """The ground at places in these blocks, from cells halved this often. Where a block has
        none so fine it is anything."""
        scale, (right, lower) = np.float32(2**halved), self._moved[halved - 1]
        return np.asarray(
            cv2.remap(
                self.sheets[halved - 1].picture,
                across * scale + right.take(block),
                down * scale + lower.take(block),
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            ),
            np.uint8,
        )


def _moves(sheet: Sheet, halved: int) -> tuple[Floats32, Floats32]:
    """How far each block of the map is moved to be in its place on a sheet, in the sheet's pixels
    right and down."""
    row, column = np.indices(sheet.places.shape)
    down, across = sheet.corner(np.maximum(sheet.places, 0))
    many = BLOCK * 2**halved
    # The colour of a pixel is that of its middle.
    return (
        (across - column * many - 0.5).astype(np.float32).ravel(),
        (down - row * many - 0.5).astype(np.float32).ravel(),
    )


def _empty(there: NDArray[np.bool_], side: int) -> Sheet:
    count = int(there.sum())
    across = min(math.ceil(math.sqrt(count)), _WIDEST // side)
    places = np.full(there.shape, -1, np.int32)
    places[there] = np.arange(count)
    picture = np.zeros((math.ceil(count / across) * side, across * side, 3), np.uint8)
    return Sheet(picture, places, side, across)
