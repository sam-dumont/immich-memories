"""Looking at a painted country: tilted, with hills that hide what lies behind them, or straight
from above.

Both views answer the same three questions: how the ground looks, where a place is on the screen,
and whether it can be seen from here. A tilted view marches outwards from the camera once per
direction, so what is hidden is exact and the horizon is a real one.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import NamedTuple, Protocol

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.processing.memory_budget import available_cpus
from immich_memories.route_map.gpu_view import Scene
from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.plane import Floats32, Grid
from immich_memories.route_map.sight import (
    ACROSS,
    Sight,
    highest_before,
    meets,
    on_ground,
    smooth_edges,
)
from immich_memories.route_map.terrain import Style, Terrain
from immich_memories.tracks.line import Floats

__all__ = [
    "EDGE_SHARE",
    "Above",
    "Lens",
    "Pose",
    "Spots",
    "Tilted",
    "View",
    "up_to_the_hills",
    "visible_ground",
]

# Rows and columns of the screen the angles are worked out for; what lies between is even.
_EVERY = 16
# How many rows and columns are worked on at once, multiples of `_EVERY`. What lies so close together
# is about as far away, so it is read from a few copies of the ground, not from all of them. In
# smaller tiles the threads spend their time waiting for each other.
_ROWS, _COLUMNS = 256, 512
# How often the ground is read for one pixel: seen at a slant, it covers more of it from front to back
# than from side to side.
_READ = ACROSS
# From how many times as deep as it is wide on it counts as slanted.
_SLANTED = 2.0
# Tiles of one frame drawn side by side: with more of them each waits for the memory.
_AT_ONCE = 4
# A copy of the ground is chosen a little coarser than a pixel is, so nothing shimmers.
CALMER = 1.25


@dataclass(frozen=True)
class Pose:
    """Where a camera looks: a place on the ground and its height, from `distance` metres,
    `pitch` degrees down and towards `heading` degrees clockwise from north. The place stands on
    the pixel (`across`, `down`) of a frame this large; `focal` is the lens, in pixels."""

    x: float
    y: float
    z: float
    distance: float
    pitch: float
    heading: float
    focal: float
    across: float
    down: float
    width: int
    height: int


class View(Protocol):
    pose: Pose

    def ground(self) -> Pixels:
        """The frame with nothing on it yet."""
        ...

    def place(self, x: Floats, y: Floats, z: Floats) -> tuple[Floats, Floats]:
        """Where places are on the screen, one row each, and how many metres away."""
        ...

    def clear(self, x: Floats, y: Floats, z: Floats) -> Floats:
        """By how many rows of the frame each place stands clear of the hills before it, less than
        none where one hides it."""
        ...


class Lens:
    """The geometry of a pose, without any ground."""

    def __init__(self, pose: Pose) -> None:
        self.pose = pose
        down, turn = math.radians(pose.pitch), math.radians(pose.heading)
        self.turn = turn
        self.ahead = np.array(
            [math.sin(turn) * math.cos(down), -math.cos(turn) * math.cos(down), -math.sin(down)]
        )
        self.right = np.array([math.cos(turn), math.sin(turn), 0.0])
        self.up = np.array(
            [math.sin(turn) * math.sin(down), -math.cos(turn) * math.sin(down), math.cos(down)]
        )
        self.eye = np.array([pose.x, pose.y, pose.z]) - self.ahead * pose.distance

    def place(self, x: Floats, y: Floats, z: Floats) -> tuple[Floats, Floats]:
        way = np.stack([x - self.eye[0], y - self.eye[1], z - self.eye[2]], axis=-1)
        ahead = way @ self.ahead
        safe = np.maximum(ahead, 1.0)
        pose = self.pose
        across = pose.across + pose.focal * (way @ self.right) / safe
        down = pose.down - pose.focal * (way @ self.up) / safe
        return np.stack([across, down], axis=-1), ahead

    def angles(self) -> tuple[Floats, Floats]:
        """The direction and the slope of what every sixteenth pixel looks at."""
        pose = self.pose
        u, v = np.meshgrid(
            (np.arange(0, pose.width + _EVERY, _EVERY) - pose.across) / pose.focal,
            (pose.down - np.arange(0, pose.height + _EVERY, _EVERY)) / pose.focal,
        )
        way = self.ahead + u[..., None] * self.right + v[..., None] * self.up
        sin, cos = math.sin(self.turn), math.cos(self.turn)
        aside, forward = (
            way[..., 0] * cos + way[..., 1] * sin,
            way[..., 0] * sin - way[..., 1] * cos,
        )
        return np.arctan2(aside, forward), way[..., 2] / np.hypot(way[..., 0], way[..., 1])


def _sight(
    lens: Lens,
    between: tuple[float, float],
    grid: Grid,
    far: float,
    density: float = 1.0,
    across: int = ACROSS,
) -> tuple[Sight, Floats32, Floats32]:
    """What a pose looks over, and the row and the column of what every sixteenth pixel looks at."""
    aside, slope = lens.angles()
    sight = Sight.over(
        lens.eye,
        lens.turn,
        (float(aside.min()), float(aside.max())),
        (float(slope.min()), min(float(slope.max()), _STEEPEST)),
        lens.pose.focal * density,
        grid,
        between,
        5.5 * far,
        across,
    )
    first, last = sight.directions
    # Of a picture that has one column for the `across` that a pixel is made of.
    columns = (aside - first) / (last - first) * (sight.columns / across) - 0.5
    return sight, sight.row_of(slope).astype(np.float32), columns.astype(np.float32)


def in_sight(
    rows: Floats32, columns: Floats32, parts: tuple[int, int], size: tuple[int, int]
) -> NDArray[np.bool_]:
    """Which parts of a picture, `size` cells each, are read by a frame that takes these rows and
    columns of it at the corners of its patches."""
    corners = [
        np.stack([at[:-1, :-1], at[:-1, 1:], at[1:, :-1], at[1:, 1:]]) for at in (rows, columns)
    ]
    (top, left), (bottom, right) = (
        [
            np.clip((of(at, axis=0) + beside) // cells, 0, count - 1).astype(int)
            for at, count, cells in zip(corners, parts, size, strict=True)
        ]
        # One more to each side is read between two cells, and one more at a hill's edge.
        for of, beside in ((np.min, -2), (np.max, 2))
    )
    # Each patch adds itself where it begins and takes itself away where it ends.
    count = np.zeros((parts[0] + 1, parts[1] + 1), int)
    for row, column, by in (
        (top, left, 1),
        (bottom + 1, right + 1, 1),
        (top, right + 1, -1),
        (bottom + 1, left, -1),
    ):
        np.add.at(count, (row, column), by)
    return np.asarray(count.cumsum(axis=0).cumsum(axis=1)[:-1, :-1] > 0)


def _parts(count: int, some: int) -> Iterator[slice]:
    for start in range(0, count, some):
        yield slice(start, min(start + some, count))


class _Ground(NamedTuple):
    x: Floats32
    y: Floats32
    # How much of it the air hides, up to 1.
    haze: Floats32


def _ground_under(sight: Sight, turns: Floats, away: Floats32, air: Air, grid: Grid) -> _Ground:
    """Where on the plane each direction, one of the `turns` for a column, and angle ends."""
    x = (sight.eye[0] + away * np.sin(turns)[None]).astype(np.float32)
    y = (sight.eye[1] - away * np.cos(turns)[None]).astype(np.float32)
    haze = np.zeros(away.shape, np.float32)
    if away.max() > air.clear:
        past = np.maximum(away - air.clear, 0) / air.reach
        haze = 1 - np.exp(-(past ** np.float32(THICKENS)))
    haze[away >= sight.steps[-1]] = 1
    inside = np.minimum(
        np.minimum(x - grid.x0, grid.x0 + grid.columns * grid.cell - x),
        np.minimum(y - grid.y0, grid.y0 + grid.rows * grid.cell - y),
    )
    if inside.min() < air.edge:
        haze = np.maximum(haze, 1 - np.clip(inside / air.edge, 0, 1) ** np.float32(ENDS))
    return _Ground(x, y, haze.astype(np.float32))


class Air(NamedTuple):
    """The metres one sees clearly, how far the air then lets one see, and over how many the ground
    fades at its own edge."""

    clear: float
    reach: float
    edge: float

    @classmethod
    def over(cls, style: Style, grid: Grid, distance: float) -> Air:
        most = EDGE_SHARE * grid.cell * min(grid.columns, grid.rows)
        return cls(distance * 1.3, _reach_of(style, distance), min(style.edge, most))


def _reach_of(style: Style, distance: float) -> float:
    """It is thinner from higher up: what the camera looks at is never lost in it."""
    return max(style.far, _THINNER * distance)


_THINNER = 1.2
# How the haze grows with the way through it, and the ground's edge with the way to it.
THICKENS, ENDS = 1.35, 0.7
# The most of a map's own size that may fade at its edges.
EDGE_SHARE = 0.06


class Tilted:
    """A terrain seen at an angle."""

    def __init__(self, terrain: Terrain, pose: Pose) -> None:
        self.pose = pose
        self._terrain = terrain
        self._lens = Lens(pose)
        far = _reach_of(terrain.style, pose.distance)
        self._sight, self._rows, self._columns = _sight(
            self._lens, terrain.between, terrain.grid, far
        )
        self._air = Air.over(terrain.style, terrain.grid, pose.distance)

    def place(self, x: Floats, y: Floats, z: Floats) -> tuple[Floats, Floats]:
        return self._lens.place(x, y, z)

    def ground(self) -> Pixels:
        land = self._terrain.style.land
        scene = Scene(self._sight, self.pose, self._air, land.haze, land.sky)
        drawn = self._terrain.chip.ground(scene)
        return self._on_the_processor() if drawn is None else drawn

    def _on_the_processor(self, across: int = 1) -> Pixels:
        """With one column to a pixel that reads the ground twice: a second march costs too much."""
        terrain, far = self._terrain, _reach_of(self._terrain.style, self.pose.distance)
        sight, _, _ = _sight(self._lens, terrain.between, terrain.grid, far, across=across)
        shown = np.zeros((sight.rows, sight.columns // across, 3), np.uint8)
        parts = math.ceil(sight.rows / _ROWS), math.ceil(sight.columns / _COLUMNS)
        seen = in_sight(self._rows, self._columns, parts, (_ROWS, _COLUMNS // across))
        with ThreadPoolExecutor(
            min(_AT_ONCE, available_cpus()), thread_name_prefix="ground"
        ) as pool:
            for _ in pool.map(
                partial(self._draw, sight, across, seen, shown), _parts(sight.columns, _COLUMNS)
            ):
                pass
        frame = np.empty((self.pose.height, self.pose.width, 3), np.uint8)
        for rows in _parts(len(frame), _ROWS):
            aside, down = (self._finer(each, rows) for each in (self._columns, self._rows))
            frame[rows] = cv2.remap(
                shown, aside, down, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            )
        return frame

    def _draw(
        self, sight: Sight, across: int, seen: NDArray[np.bool_], shown: Pixels, columns: slice
    ) -> None:
        """Some directions of the picture by angles."""
        wanted = seen[:, columns.start // _COLUMNS]
        if not wanted.any():
            return
        met = meets(sight, self._terrain.heights, self._terrain.grid, columns)
        drawn = np.zeros((*met.away.shape, 3), np.float32)
        for rows, show in zip(_parts(len(drawn), _ROWS), wanted, strict=True):
            if show:
                drawn[rows] = self._by_angle(sight, across, met.away, rows, columns)
        smooth_edges(drawn, met.edge)
        own = drawn if across == 1 else drawn.reshape(len(drawn), -1, across, 3).mean(axis=2)
        shown[:, columns.start // across : columns.stop // across] = np.rint(own)

    def _finer(self, angles: Floats32, rows: slice) -> Floats32:
        """What is known for every sixteenth pixel, for each pixel of these rows."""
        move = np.array([[1 / _EVERY, 0, 0], [0, 1 / _EVERY, rows.start / _EVERY]], np.float32)
        whole = cv2.warpAffine(
            angles,
            move,
            (self.pose.width, rows.stop - rows.start),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )
        return np.asarray(whole, np.float32)

    def _by_angle(
        self, sight: Sight, across: int, all_away: Floats32, rows: slice, columns: slice
    ) -> Floats32:
        """The ground under its air, for some rows of angles and some directions."""
        grid = self._terrain.grid
        away, turns = all_away[rows], sight.turns()[columns]
        under = _ground_under(sight, turns, away, self._air, grid)
        deep = _deep(all_away, rows)
        covers = np.maximum(away / np.float32(self.pose.focal), deep / _READ) * np.float32(CALMER)
        view = np.zeros((*away.shape, 3), np.float32)
        # The columns that make a pixel share its reads. One by itself does them all, or a single one
        # in the middle where it sees the ground hardly slanted.
        slanted = across > 1 or np.median(deep / away) * self.pose.focal > _SLANTED
        reads = _READ // across if slanted else 1
        for read in range(reads):
            part = (np.arange(columns.start, columns.stop) % across + read + 0.5) / (
                reads * across
            ) - 0.5
            sin, cos = (np.asarray(of(turns) * part, np.float32) for of in (np.sin, np.cos))
            view += self._country(under.x + deep * sin, under.y - deep * cos, covers)
        view /= np.float32(reads)
        if under.haze.any():
            sky = away >= sight.steps[-1]
            view += (self._air_there(sight, rows, sky) - view) * under.haze[..., None]
        return view

    def _country(self, x: Floats32, y: Floats32, covers: Floats32) -> Floats32:
        """The painted ground without any air, each part from the copy that suits how many metres
        of it a pixel `covers`."""
        grid, copies, close = self._terrain.grid, self._terrain.copies, self._terrain.close
        across, down = (x - np.float32(grid.x0)) / grid.cell, (y - np.float32(grid.y0)) / grid.cell
        level = np.log2(covers / np.float32(grid.cell))
        if close is None:
            np.maximum(level, 0, out=level)
        else:
            block = close.block_at(across, down)
            np.maximum(level, close.finest.take(block), out=level)
        np.minimum(level, len(copies) - 1, out=level)
        view = np.zeros((*covers.shape, 3), np.float32)
        for number in range(math.floor(level.min()), math.ceil(float(level.max())) + 1):
            share = np.maximum(1 - np.abs(level - number), 0)
            rows = np.flatnonzero(share.max(axis=1) > 0)
            if not len(rows):
                continue
            part = slice(int(rows[0]), int(rows[-1]) + 1)
            if close is not None and number < 0:
                drawn = close.colours(-number, across[part], down[part], block[part])
            else:
                scale, half = np.float32(2.0**-number), np.float32(0.5)
                drawn = np.asarray(
                    cv2.remap(
                        copies[number],
                        across[part] * scale - half,
                        down[part] * scale - half,
                        cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE,
                    ),
                    np.uint8,
                )
            _add(view[part], drawn, share[part])
        return view

    def _air_there(self, sight: Sight, rows: slice, sky: np.ndarray) -> Floats32:
        """The haze over the ground, and the sky above the horizon."""
        style = self._terrain.style
        start, end = sight.angles
        angles = start + (np.arange(rows.start, rows.stop) + 0.5) / sight.rows * (end - start)
        above = np.clip(angles / SKY_AT, 0, 1)
        haze, blue = np.array(style.land.haze, np.float32), np.array(style.land.sky, np.float32)
        lifted = haze + (blue - haze) * above[:, None, None].astype(np.float32)
        return np.where(sky[..., None], lifted, haze)

    def clear(self, x: Floats, y: Floats, z: Floats) -> Floats:
        sight, terrain = self._sight, self._terrain
        places = on_ground(sight, x, y, z)
        highest = terrain.chip.highest_before(sight, places.turns, places.away)
        if highest is None:
            highest = highest_before(sight, terrain.heights, terrain.grid, places)
        return np.asarray(places.row - highest, float)


# The angle at which the sky is as blue as it gets, and the steepest a frame looks up.
SKY_AT, _STEEPEST = 0.22, 0.35


def _add(view: Floats32, drawn: np.ndarray, share: Floats32) -> None:
    """Add so much of a picture to another, for each pixel."""
    # OpenCV: with three colours at the end of it NumPy takes several times as long.
    every = cv2.merge((share, share, share))
    cv2.add(view, cv2.multiply(drawn, every, dtype=cv2.CV_32F), dst=view)


def _deep(away: Floats32, rows: slice) -> Floats32:
    """The metres of ground a row of angles covers from front to back."""
    here = np.arange(rows.start, rows.stop)
    above = away[np.minimum(here + 1, len(away) - 1)] - away[rows]
    below = away[rows] - away[np.maximum(here - 1, 0)]
    # At a crest the next row is on the hill behind: the one before says it.
    return np.asarray(np.minimum(np.abs(above), np.abs(below)), np.float32)


class Above:
    """The same painted country from straight above: one picture, moved and turned.

    A frame costs a single warp, so this is what a machine without a graphics chip draws."""

    def __init__(self, terrain: Terrain, pose: Pose) -> None:
        self.pose = pose
        self._terrain = terrain
        self._metres = pose.distance / pose.focal
        turn = math.radians(pose.heading)
        self._cos, self._sin = math.cos(turn), math.sin(turn)

    def place(self, x: Floats, y: Floats, z: Floats) -> tuple[Floats, Floats]:
        across, down = x - self.pose.x, y - self.pose.y
        return (
            np.stack(
                [
                    self.pose.across + (across * self._cos + down * self._sin) / self._metres,
                    self.pose.down + (down * self._cos - across * self._sin) / self._metres,
                ],
                axis=-1,
            ),
            np.full(len(across), self.pose.distance),
        )

    def ground(self) -> Pixels:
        grid, copies = self._terrain.grid, self._terrain.copies
        covers = max(self._metres / grid.cell, 1)
        number = min(len(copies) - 1, math.floor(math.log2(covers) + 0.35))
        cell = grid.cell * 2**number
        scale = self._metres / cell
        turned = np.array([[self._cos, -self._sin], [self._sin, self._cos]]) * scale
        corner = np.array([self.pose.x - grid.x0, self.pose.y - grid.y0]) / cell - 0.5
        move = np.column_stack([turned, corner - turned @ [self.pose.across, self.pose.down]])
        return np.asarray(
            cv2.warpAffine(
                copies[number],
                move,
                (self.pose.width, self.pose.height),
                flags=(cv2.INTER_CUBIC if scale < 0.8 else cv2.INTER_LINEAR) | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_REPLICATE,
            ),
            np.uint8,
        )

    def clear(self, x: Floats, y: Floats, z: Floats) -> Floats:
        return np.full(len(x), np.inf)


def up_to_the_hills(
    at: Floats, wide: Floats, clear: Floats
) -> tuple[Floats, Floats, NDArray[np.bool_]]:
    """A line's points on the frame, with whatever else is known of each, how wide it is there, and
    which are seen, with a point more wherever it goes behind a hill or comes out: it ends at the
    hill's edge, not at a point."""
    seen = clear >= 0
    # A single point in the shade of a crest isn't a hill.
    seen[1:-1] |= seen[:-2] & seen[2:]
    before = np.flatnonzero(seen[1:] != seen[:-1])
    one, two = clear[before], clear[before + 1]
    # One of the two may be such a point.
    share = np.clip(one / np.where(one == two, 1, one - two), 0, 1)
    # Each belongs to the piece that ends there: the next one begins with the point before it.
    return (
        np.insert(at, before + 1, at[before] + (at[before + 1] - at[before]) * share[:, None], 0),
        np.insert(wide, before + 1, wide[before] + (wide[before + 1] - wide[before]) * share),
        np.insert(seen, before + 1, seen[before]),
    )


class Spots(NamedTuple):
    """Places a camera sees: metres on the plane, the metres one of its pixels covers there, and
    the share of the frame each place stands for."""

    x: Floats
    y: Floats
    covers: Floats
    share: float


# Hidden by the air more than this, nobody sees how fine the ground is.
_LOST = 0.93
# A sixth of the screen's pixels is enough to know what is on it.
_COARSE = 0.16


def visible_ground(
    heights: Floats32, grid: Grid, style: Style, pose: Pose, *, tilted: bool
) -> Spots:
    """What of the ground a pose shows, from heights that may be coarse: it decides what has to
    be fetched, before anything is painted."""
    if not tilted:
        return _from_above(pose)
    lens = Lens(pose)
    far = _reach_of(style, pose.distance)
    sight, _, _ = _sight(lens, (float(heights.min()), float(heights.max())), grid, far, _COARSE, 1)
    away = meets(sight, heights, grid, slice(0, sight.columns)).away
    under = _ground_under(sight, sight.turns(), away, Air.over(style, grid, pose.distance), grid)
    shown = under.haze < _LOST
    covers = away[shown] / pose.focal * CALMER
    return Spots(
        under.x[shown].astype(float),
        under.y[shown].astype(float),
        covers.astype(float),
        1 / shown.size,
    )


def _from_above(pose: Pose) -> Spots:
    metres, turn = pose.distance / pose.focal, math.radians(pose.heading)
    across, down = np.meshgrid(
        (np.linspace(0, pose.width, 97) - pose.across) * metres,
        (np.linspace(0, pose.height, 97) - pose.down) * metres,
    )
    x = pose.x + across * math.cos(turn) - down * math.sin(turn)
    y = pose.y + across * math.sin(turn) + down * math.cos(turn)
    return Spots(x.ravel(), y.ravel(), np.full(x.size, metres), 1 / x.size)
