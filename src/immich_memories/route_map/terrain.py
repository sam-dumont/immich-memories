"""The country around a route as a painted map: soft colours for what grows there, and light and
shade from its real heights.

`Terrain` is a grid of square cells on the route's `Plane`, a picture of it lit by one low sun,
and smaller copies of that picture for ground far away. Its heights are already drawn out as
much as the style says, so whoever stands something on it takes them as they are.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Self

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.close_up import Blocks, CloseUp, Part
from immich_memories.route_map.gpu_view import Chip
from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.plane import Floats32, Grid, finer_than_usual
from immich_memories.route_map.satellite import NEAR, TOWN, Structure, between_the_cells, into_paper
from immich_memories.route_map.side_by_side import side_by_side
from immich_memories.titles.map_colours import PLAINS_LAND, Land
from immich_memories.titles.map_look import Look
from immich_memories.tracks.line import Floats

__all__ = ["PLAINS", "ClosePictures", "Printed", "Style", "Surface", "Terrain", "Tone", "style_for"]

# ESA WorldCover's classes for each kind of ground. The order counts: they are mixed one by one.
WATER_CLASSES = (80, 0)
_CLASSES: Mapping[str, tuple[int, ...]] = {
    "tree": (10, 95),
    "shrub": (20,),
    "grass": (30, 100),
    "crop": (40,),
    "built": (50,),
    "bare": (60,),
    "snow": (70,),
    "water": WATER_CLASSES,
    "wet": (90,),
}
# How far each kind runs into its neighbours, in cells. In finer ones as far as in those: the land
# cover knows places of ten metres, and its corners would show.
_SOFT = {"water": 1.0, "tree": 1.9}
_SOFT_OTHERS = 3.0
# Painting takes about 130 bytes for a cell of a band, some of the cells around it included.
_BAND_CELLS, _BYTES_A_CELL = 500_000, 150
# Drawing blocks once more takes about this much for each of their finest cells.
_BYTES_A_FINE_CELL = 60
_MIPS = 6


@dataclass(frozen=True)
class Style:
    """A painted country: colours low and high, how heights and light are drawn, and the air."""

    land: Land = field(repr=False)
    taller: float
    smooth: float
    texture: float
    # How much of one plain grey is mixed in, so that flat country stays quiet behind the line.
    calm: float
    # Where the sun stands: from the north clockwise, and above the horizon, in degrees.
    sun: tuple[float, float]
    warm: float
    ambient: float
    shadow: float
    gain: float
    # The metres after which the air hides the ground, and over which the map's own edge fades.
    far: float
    edge: float
    # Seen this steeply from above, in degrees.
    pitch: float
    # Seen through a longer lens, so that hills stand up.
    hilly: bool = False


PLAINS = Style(
    land=PLAINS_LAND,
    taller=1.6,
    smooth=1.3,
    texture=0.22,
    calm=0.35,
    sun=(300, 30),
    warm=0.14,
    ambient=0.64,
    shadow=0.2,
    gain=1.04,
    far=26_000,
    edge=9_000,
    pitch=43,
)
# How the hills differ: less drawn out, seen through a longer lens, with a nearer edge.
_HILLS_TALLER, _HILLS_EDGE = 1.25, 2_500
# Heights further apart than this over the day's country make it a day in the hills.
_HILLS_M = 600.0


# A town is where half of what lies within a few streets is built up.
_BLOCK_M = 120.0


def style_for(tone: Tone, look: Look) -> Style:
    hills = tone.high - tone.low > _HILLS_M
    return replace(
        PLAINS,
        land=_on_paper(look),
        taller=_HILLS_TALLER if hills else PLAINS.taller,
        warm=0.05,
        ambient=0.62,
        shadow=look.shadow,
        gain=0.95,
        sun=look.sun,
        pitch=look.pitch,
        far=60_000,
        hilly=hills,
        edge=_HILLS_EDGE if hills else PLAINS.edge,
    )


# The kinds of ground that a paper map has its own colour for.
_PRINTED = {
    "tree": ("ccd6bd", "ccd6bd"),
    "water": ("b5d0d6", "b5d0d6"),
    "snow": ("e2e8ec", "e9eef1"),
    "bare": ("ddd6c8", "e2dccf"),
    "built": ("dfd6c6", "dfd6c6"),
}
_INTO_PAPER = 0.62


def _on_paper(look: Look) -> Land:
    """The land's colours on the look's paper, in its light."""
    paper, tint = np.array(look.paper, np.float32), np.array(look.tint, np.float32)

    def printed(colour: str) -> str:
        return "".join(f"{round(float(part)):02x}" for part in np.clip(_rgb(colour) * tint, 0, 255))

    def faded(colour: str) -> str:
        own = _rgb(colour)
        return "".join(f"{round(float(part)):02x}" for part in own + (paper - own) * _INTO_PAPER)

    kinds = {
        kind: (
            (printed(_PRINTED[kind][0]), printed(_PRINTED[kind][1]))
            if kind in _PRINTED
            else (faded(low), faded(high))
        )
        for kind, (low, high) in PLAINS_LAND.kinds.items()
    }
    return Land(kinds, look.paper, look.paper)


@dataclass(frozen=True)
class Tone:
    """The heights from which colours are low ground's and high ground's, one for all the maps
    of a day."""

    low: float
    high: float

    @classmethod
    def of(cls, heights: Floats32) -> Tone:
        low, high = np.percentile(heights, [3, 99])
        return cls(float(low), float(high))


# Adds in place what a map prints over its ground, on a grid, given where its water is.
Printed = Callable[[Pixels, Grid, NDArray[np.bool_]], None]


@dataclass(frozen=True, eq=False)
class ClosePictures:
    """How bright the finest picture is right where a camera goes: for each part of these blocks,
    0 where there is none."""

    blocks: Blocks
    pictures: list[tuple[Part, NDArray[np.uint8]]] = field(repr=False)


@dataclass(frozen=True, eq=False)
class Surface:
    """What the sources say of a grid's cells: metres above the sea, the class of the land, and
    its picture from above, as roots of its brightness (0 where there is none)."""

    heights: Floats32 = field(repr=False)
    land: NDArray[np.uint8] = field(repr=False)
    grey: NDArray[np.uint8] = field(repr=False)
    # How bright a finer picture is, 0 where there is none.
    fine: NDArray[np.uint8] | None = field(default=None, repr=False)
    close: ClosePictures | None = field(default=None, repr=False)


class Terrain:
    """A picture of the country lying on its heights, ready to be looked at from anywhere."""

    def __init__(
        self,
        grid: Grid,
        heights: Floats32,
        picture: Pixels,
        style: Style,
        close: CloseUp | None = None,
    ) -> None:
        self.grid = grid
        self.style = style
        self.heights = heights
        self.between = float(heights.min()), float(heights.max())
        self.copies = _copies(picture)
        self.close = close
        self.chip = Chip(self)

    @classmethod
    def painted(
        cls,
        grid: Grid,
        surface: Surface,
        style: Style,
        tone: Tone,
        printed: Printed | None = None,
    ) -> Self:
        """Painted a band of rows at a time: what it takes on the way is a few times what the
        whole grid keeps, and a large map would not fit beside a film otherwise. The surface's
        heights become the terrain's own, for the same reason."""
        heights = surface.heights
        space = Structure(surface.grey, surface.fine, heights, grid.cell)
        cv2.GaussianBlur(heights, (0, 0), style.smooth, dst=heights)
        heights *= np.float32(style.taller)
        shadow = _cast(heights, grid.cell, style.sun)
        picture = np.empty((*heights.shape, 3), np.uint8)

        def band(rows: slice) -> None:
            colours = _painted(rows, surface, heights, style, tone, finer_than_usual(grid.cell))
            water = _share_of(rows, surface.land, "water", 1.2 * finer_than_usual(grid.cell))
            snow = np.clip(_share_of(rows, surface.land, "snow", _SNOW_M / grid.cell) * 2, 0, 1)
            high = np.maximum(snow, _steep(rows, heights, grid.cell * style.taller))
            town = np.clip(_share_of(rows, surface.land, "built", _BLOCK_M / grid.cell) * 2, 0, 1)
            # A steep slope has paths and rocks too. Snow and water have nothing that lasts.
            grain = (NEAR + (TOWN.detail - NEAR) * town) * (1 - 0.92 * water) * (1 - 0.9 * snow)
            space.grain[rows] *= grain
            near = space.near[rows] * grain
            colours = into_paper(
                colours, space.light[rows], space.colour(rows), town, water, high, near
            )
            np.clip(colours, 0, 255, out=colours)
            dark = shadow[rows].astype(np.float32) / np.float32(255)
            picture[rows] = _lit(colours, rows, heights, dark, grid.cell, style)

        side_by_side(band, _bands(grid), _BAND_CELLS * _BYTES_A_CELL)
        close = None
        if surface.close is not None:
            close = _closer(surface.close, picture, space.grain, surface.land, printed)
        if printed is not None:
            printed(picture, grid, np.isin(surface.land, WATER_CLASSES))
        return cls(grid, heights, picture, style, close)

    def height_at(self, x: Floats | float, y: Floats | float) -> Floats:
        """How high the drawn ground is there; past the edge, as at the edge."""
        across = (np.atleast_1d(x) - self.grid.x0) / self.grid.cell - 0.5
        down = (np.atleast_1d(y) - self.grid.y0) / self.grid.cell - 0.5
        return np.asarray(sampled(self.heights, across, down), float)


def sampled(values: np.ndarray, across: Floats, down: Floats) -> np.ndarray:
    """Values between cells for a row of places of any length (OpenCV stops at 32767)."""
    parts = [
        cv2.remap(
            values,
            across[start : start + 30_000].astype(np.float32).reshape(-1, 1),
            down[start : start + 30_000].astype(np.float32).reshape(-1, 1),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )[:, 0]
        for start in range(0, len(across), 30_000)
    ]
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def _closer(
    close: ClosePictures,
    picture: Pixels,
    grain: NDArray[np.float16],
    land: NDArray[np.uint8],
    printed: Printed | None,
) -> CloseUp:
    """The painted land once more in its finest cells, with what the picture shows in them."""
    blocks = close.blocks
    kept = CloseUp(blocks)

    def finer(one: tuple[Part, NDArray[np.uint8]]) -> None:
        part, fine = one
        grid, many = blocks.grid_of(part), 2**part.halved
        within = _Within(blocks.grid, grid)
        light = between_the_cells(fine, within.of(grain, cv2.INTER_LINEAR), grid.cell, many)
        colours = within.of(picture, cv2.INTER_CUBIC) * np.exp(light)[..., None]
        drawn = np.clip(colours, 0, 255).astype(np.uint8)
        if printed is not None:
            printed(drawn, grid, np.isin(within.of(land, cv2.INTER_NEAREST), WATER_CLASSES))
        kept.keep(part, drawn)

    largest = max((fine.size for _, fine in close.pictures), default=1)
    side_by_side(finer, close.pictures, largest * _BYTES_A_FINE_CELL)
    return kept


class _Within:
    """Reads a grid's values on the finer cells of a part of it."""

    def __init__(self, whole: Grid, part: Grid) -> None:
        self._size = (part.columns, part.rows)
        scale = part.cell / whole.cell
        # The cells of the whole around it: float16 is read by none of OpenCV.
        left, top = (part.x0 - whole.x0) / whole.cell, (part.y0 - whole.y0) / whole.cell
        self._rows, self._columns = (
            slice(max(0, math.floor(start) - 2), math.ceil(start + count * scale) + 2)
            for start, count in ((top, part.rows), (left, part.columns))
        )
        self._move = np.array(
            [
                [scale, 0, left + scale / 2 - 0.5 - self._columns.start],
                [0, scale, top + scale / 2 - 0.5 - self._rows.start],
            ]
        )

    def of(self, values: np.ndarray, how: int) -> Floats32:
        return np.asarray(
            cv2.warpAffine(
                values[self._rows, self._columns].astype(np.float32),
                self._move,
                self._size,
                flags=how | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_REPLICATE,
            ),
            np.float32,
        )


def _bands(grid: Grid) -> Iterator[slice]:
    rows = max(32, _BAND_CELLS // grid.columns)
    for start in range(0, grid.rows, rows):
        yield slice(start, min(start + rows, grid.rows))


def _wider(rows: slice, whole: int, sigma: float) -> tuple[slice, slice]:
    """The rows a blur of these needs around them, and where these are among those."""
    # OpenCV looks four sigmas far.
    reach = math.ceil(4 * sigma) + 1
    start = max(0, rows.start - reach)
    around = slice(start, min(whole, rows.stop + reach))
    return around, slice(rows.start - start, rows.stop - start)


def _painted(
    rows: slice, surface: Surface, heights: Floats32, style: Style, tone: Tone, finer: float
) -> Floats32:
    """The colours of the land in these rows, without light. RGB."""
    around, own = _wider(rows, len(heights), _SOFT_OTHERS * finer)
    land = surface.land[around]
    high_up = (heights[around] / np.float32(style.taller) - tone.low) / max(
        tone.high - tone.low, 60.0
    )
    up = np.clip(high_up, 0, 1)[..., None]
    colours = np.zeros((*land.shape, 3), np.float32)
    total = np.zeros(land.shape, np.float32)
    for kind, classes in _CLASSES.items():
        there = np.isin(land, classes)
        if not there.any():
            continue
        share = np.asarray(
            cv2.GaussianBlur(
                there.astype(np.float32), (0, 0), _SOFT.get(kind, _SOFT_OTHERS) * finer
            )
            + 1e-6,
            np.float32,
        )
        low, high = map(_rgb, style.land.kinds[kind])
        colours += (low + (high - low) * up) * share[..., None]
        total += share
    colours /= total[..., None]
    return np.asarray(colours[own], np.float32)


def _share_of(rows: slice, land: NDArray[np.uint8], kind: str, soft: float) -> Floats32:
    """How much of each cell in these rows is of one kind, its edge softened."""
    around, own = _wider(rows, len(land), soft)
    there = np.isin(land[around], _CLASSES[kind]).astype(np.float32)
    return np.asarray(cv2.GaussianBlur(there, (0, 0), soft)[own], np.float32)


def _steep(rows: slice, whole: Floats32, cell: float) -> Floats32:
    """How much of a mountainside each cell in these rows is: none up to a hill, all on a wall."""
    wide = _SLOPE_M / cell
    around, own = _wider(rows, len(whole), wide)
    heights = cv2.GaussianBlur(whole[around], (0, 0), wide)
    across = cv2.Sobel(heights, cv2.CV_32F, 1, 0, ksize=3) / np.float32(8 * cell)
    down = cv2.Sobel(heights, cv2.CV_32F, 0, 1, ksize=3) / np.float32(8 * cell)
    share = np.clip((np.hypot(across, down)[own] - 0.18) / 0.32, 0, 1)
    return np.asarray(share * share * (3 - 2 * share), np.float32)


# Metres: how softly the snow's edge and a slope end for the picture that lies on them.
_SNOW_M, _SLOPE_M = 60.0, 80.0


def _lit(
    colours: Floats32, rows: slice, whole: Floats32, shadow: Floats32, cell: float, style: Style
) -> Pixels:
    """These rows of the painted land under a low sun: warm where it shines, blue in the shade."""
    wide = 220 / cell
    around, own = _wider(rows, len(whole), wide)
    heights = whole[around]
    turn, up = (math.radians(angle) for angle in style.sun)
    sun = (math.sin(turn) * math.cos(up), -math.cos(turn) * math.cos(up), math.sin(up))
    across = cv2.Sobel(heights, cv2.CV_32F, 1, 0, ksize=3) / np.float32(8 * cell)
    down = cv2.Sobel(heights, cv2.CV_32F, 0, 1, ksize=3) / np.float32(8 * cell)
    straight = 1 / np.sqrt(across * across + down * down + 1)
    light = np.maximum((sun[2] - across * sun[0] - down * sun[1]) * straight, 0) / sun[2]
    light = 1 + (light - 1) * np.float32(0.85 if style.sun[1] > 25 else 0.62)
    light = np.clip(light[own] * (1 - style.shadow * shadow), 0, 1.45)
    valley = np.clip((heights - cv2.GaussianBlur(heights, (0, 0), wide)) / 160, -1, 1)
    open_ = 1 + 0.1 * valley[own]
    warm = style.warm
    in_sun = np.array([1 + 0.17 * warm, 1 - 0.13 * warm, 1 - 0.46 * warm], np.float32)
    in_shade = np.array([1 - 0.08 * warm, 1.0, 1 + 0.22 * warm], np.float32)
    picture = np.empty(colours.shape, np.uint8)
    for channel in range(3):
        shine = style.ambient * in_shade[channel] + (1 - style.ambient) * in_sun[channel] * light
        lit = colours[..., channel] * shine * open_ * np.float32(style.gain)
        picture[..., channel] = np.clip(lit, 0, 255)
    return picture


def _cast(heights: Floats32, cell: float, sun: tuple[float, float]) -> NDArray[np.uint8]:
    """Soft cast shadows, up to 255, marched towards the sun on a quarter of the grid."""
    small = cv2.resize(heights, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    metres = cell * 4
    turn, falls = math.radians(sun[0]), math.tan(math.radians(sun[1]))
    towards = math.sin(turn), -math.cos(turn)
    above = np.full(small.shape, -1e6, np.float32)
    size = (small.shape[1], small.shape[0])
    ups = float(small.max() - small.min())
    step = 1.0
    for _ in range(70):
        move = np.array([[1, 0, towards[0] * step], [0, 1, towards[1] * step]], np.float32)
        shifted = cv2.warpAffine(
            small,
            move,
            size,
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )
        np.maximum(above, shifted - step * metres * falls, out=above)
        step = step * 1.07 + 0.6
        if step * metres * falls > ups:
            break
    dark = cv2.GaussianBlur(np.clip((above - small) / 14, 0, 1), (0, 0), 1)
    whole = (heights.shape[1], heights.shape[0])
    soft = np.rint(dark * 255).astype(np.uint8)
    return np.asarray(cv2.resize(soft, whole, interpolation=cv2.INTER_LINEAR), np.uint8)


def _copies(picture: Pixels) -> tuple[Pixels, ...]:
    copies = [picture]
    while len(copies) < _MIPS and min(copies[-1].shape[:2]) > 8:
        copies.append(np.asarray(cv2.pyrDown(copies[-1]), np.uint8))
    return tuple(copies)


def _rgb(colour: str) -> Floats32:
    return np.array([int(colour[n : n + 2], 16) for n in (0, 2, 4)], np.float32)
