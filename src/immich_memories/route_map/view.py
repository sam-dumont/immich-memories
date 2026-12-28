"""Looking at a painted country: tilted, with hills that hide what lies behind them, or straight
from above.

Both views answer the same three questions: how the ground looks, where a place is on the screen,
and whether it can be seen from here. A tilted view marches outwards from the camera once per
direction, so what is hidden is exact and the horizon is a real one.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple, Protocol

import cv2
import numpy as np

from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.plane import Floats32, Grid
from immich_memories.route_map.terrain import Style, Terrain
from immich_memories.tracks.line import Floats

__all__ = ["EDGE_SHARE", "Above", "Lens", "Pose", "Spots", "Tilted", "View", "visible_ground"]

# Rows and columns of the screen the angles are worked out for; what lies between is even.
_EVERY = 16
_STEPS = 500
# How many rows are worked on at once, a multiple of `_EVERY`.
_ROWS = 128
# Drawn a little coarser than the screen and scaled up: the ground is soft anyway.
_DENSITY = 0.77
_EARTH_BENDS = 1.27e7
# A copy of the ground is chosen a little coarser than a pixel is, so nothing shimmers.
_CALMER = 1.25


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

    def seen(self, x: Floats, y: Floats, z: Floats) -> np.ndarray:
        """Which of the places no hill hides."""
        ...


class _Seen(NamedTuple):
    """How far the ground is in every direction the frame shows: a row for each angle, from the
    lowest up, a column for each direction."""

    away: Floats32
    directions: tuple[float, float]
    angles: tuple[float, float]
    rows: Floats32
    columns: Floats32
    sky: np.ndarray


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


def _look_out(lens: Lens, heights: Floats32, grid: Grid, far: float, density: float) -> _Seen:
    """March over the heights once for every direction: what each angle of the frame meets."""
    pose = lens.pose
    aside, slope = lens.angles()
    first, last = float(aside.min()), float(aside.max())
    lowest, highest = float(slope.min()), min(float(slope.max()), 0.35)
    start, end = math.atan(lowest), math.atan(highest)
    columns = max(64, int((last - first) * pose.focal * 1.05 * density))
    # Rows are even in angle, so near and far keep the same sharpness.
    rows = max(64, int((end - start) * pose.focal * 1.12 * density))
    clear = (lens.eye[2] - float(heights.max())) / max(-lowest, 0.05) * 0.9
    furthest = 5.5 * far
    nearest = min(max(60.0, clear), furthest / 2)
    steps = nearest * np.exp(np.linspace(0, math.log(furthest / nearest), _STEPS))
    steps = steps.astype(np.float32)
    turns = lens.turn + first + (np.arange(columns) + 0.5) / columns * (last - first)
    x = lens.eye[0] + steps[:, None] * np.sin(turns)[None]
    y = lens.eye[1] - steps[:, None] * np.cos(turns)[None]
    high = cv2.remap(
        heights,
        ((x - grid.x0) / grid.cell - 0.5).astype(np.float32),
        ((y - grid.y0) / grid.cell - 0.5).astype(np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    away = steps[:, None]
    angle = np.arctan((high - away**2 / _EARTH_BENDS - lens.eye[2]) / away)
    # What is lower than something nearer is behind it.
    row = (np.maximum.accumulate(angle, axis=0) - start) / (end - start) * rows - 0.5
    met = np.clip(np.ceil(row), 0, rows).astype(np.int32)
    first_step = np.full((rows + 1, columns), _STEPS, np.int16)
    every = np.broadcast_to(np.arange(columns), (_STEPS, columns))
    counted = np.broadcast_to(np.arange(_STEPS - 1, -1, -1)[:, None], (_STEPS, columns))
    first_step[met[::-1], every[::-1]] = counted
    first_step = np.minimum.accumulate(first_step[::-1], axis=0)[::-1][:rows]
    sky = first_step >= _STEPS
    every_column = np.arange(columns)[None]
    seen = np.empty((rows, columns), np.float32)
    for part in _parts(rows):
        there = np.clip(first_step[part], 1, _STEPS - 1)
        before, after = row[there - 1, every_column], row[there, every_column]
        lines = np.arange(part.start, part.stop)[:, None]
        share = np.clip((lines - before) / np.maximum(after - before, 1e-6), 0, 1)
        seen[part] = steps[there - 1] * (1 - share) + steps[there] * share
    seen[sky] = furthest
    return _Seen(
        seen,
        (first, last),
        (start, end),
        ((np.arctan(slope) - start) / (end - start) * rows - 0.5).astype(np.float32),
        ((aside - first) / (last - first) * columns - 0.5).astype(np.float32),
        sky,
    )


def _parts(rows: int) -> Iterator[slice]:
    """A frame's rows, some at a time: working on all of them at once takes several times the
    memory the frame does, and a few frames are drawn side by side."""
    for start in range(0, rows, _ROWS):
        yield slice(start, min(start + _ROWS, rows))


class _Ground(NamedTuple):
    x: Floats32
    y: Floats32
    # How much of it the air hides, up to 1.
    haze: Floats32


def _ground_under(lens: Lens, seen: _Seen, grid: Grid, style: Style) -> _Ground:
    """Where on the plane each direction and angle ends."""
    count = seen.away.shape[1]
    first, last = seen.directions
    turns = lens.turn + first + (np.arange(count) + 0.5) / count * (last - first)
    x = (lens.eye[0] + seen.away * np.sin(turns)[None]).astype(np.float32)
    y = (lens.eye[1] - seen.away * np.cos(turns)[None]).astype(np.float32)
    distance = lens.pose.distance
    past = np.maximum(seen.away - distance * 1.3, 0) / _reach_of(style, distance)
    haze = 1 - np.exp(-(past**1.35))
    haze[seen.sky] = 1
    inside = np.minimum(
        np.minimum(x - grid.x0, grid.x0 + grid.columns * grid.cell - x),
        np.minimum(y - grid.y0, grid.y0 + grid.rows * grid.cell - y),
    )
    edge = (
        1
        - np.clip(
            inside / min(style.edge, EDGE_SHARE * grid.cell * min(grid.columns, grid.rows)), 0, 1
        )
        ** 0.7
    )
    return _Ground(x, y, np.maximum(haze, edge).astype(np.float32))


def _reach_of(style: Style, distance: float) -> float:
    """How far the air lets one see. It is thinner from higher up: what the camera looks at is
    never lost in it."""
    return max(style.far, _THINNER * distance)


_THINNER = 1.2
# The most of a map's own size that may fade at its edges.
EDGE_SHARE = 0.06


class Tilted:
    """A terrain seen at an angle."""

    def __init__(self, terrain: Terrain, pose: Pose) -> None:
        self.pose = pose
        self._terrain = terrain
        self._lens = Lens(pose)
        far = _reach_of(terrain.style, pose.distance)
        self._seen = _look_out(self._lens, terrain.heights, terrain.grid, far, _DENSITY)

    def place(self, x: Floats, y: Floats, z: Floats) -> tuple[Floats, Floats]:
        return self._lens.place(x, y, z)

    def ground(self) -> Pixels:
        shown = np.empty((*self._seen.away.shape, 3), np.uint8)
        for rows in _parts(len(shown)):
            shown[rows] = self._by_angle(rows)
        frame = np.empty((self.pose.height, self.pose.width, 3), np.uint8)
        for rows in _parts(len(frame)):
            across, down = (
                self._finer(each, rows) for each in (self._seen.columns, self._seen.rows)
            )
            frame[rows] = cv2.remap(
                shown, across, down, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            )
        return frame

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

    def _by_angle(self, rows: slice) -> Pixels:
        """The ground under its air, for some rows of angles."""
        seen = self._seen._replace(away=self._seen.away[rows], sky=self._seen.sky[rows])
        under = _ground_under(self._lens, seen, self._terrain.grid, self._terrain.style)
        view = self._country(under, seen.away)
        view += (self._air(rows) - view) * under.haze[..., None]
        return np.clip(view, 0, 255).astype(np.uint8)

    def _country(self, under: _Ground, away: Floats32) -> Floats32:
        """The painted ground without any air, each part from the copy that suits its distance."""
        grid, copies = self._terrain.grid, self._terrain.copies
        covers = away / self.pose.focal / grid.cell * _CALMER
        level = np.clip(np.log2(np.maximum(covers, 1)), 0, len(copies) - 1)
        view = np.zeros((*covers.shape, 3), np.float32)
        for number in range(int(level.min()), math.ceil(float(level.max())) + 1):
            share = np.clip(1 - np.abs(level - number), 0, 1).astype(np.float32)
            rows = np.flatnonzero(share.max(axis=1) > 0)
            if not len(rows):
                continue
            part = slice(int(rows[0]), int(rows[-1]) + 1)
            cell = grid.cell * 2**number
            drawn = cv2.remap(
                copies[number],
                (under.x[part] - grid.x0) / np.float32(cell) - np.float32(0.5),
                (under.y[part] - grid.y0) / np.float32(cell) - np.float32(0.5),
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            view[part] += drawn * share[part, :, None]
        return view

    def _air(self, part: slice) -> Floats32:
        """The haze over the ground, and the sky above the horizon."""
        style = self._terrain.style
        start, end = self._seen.angles
        rows, _ = self._seen.away.shape
        angles = start + (np.arange(part.start, part.stop) + 0.5) / rows * (end - start)
        above = np.clip(angles / 0.22, 0, 1)
        haze, sky = np.array(style.land.haze, np.float32), np.array(style.land.sky, np.float32)
        lifted = haze + (sky - haze) * above[:, None, None].astype(np.float32)
        return np.where(self._seen.sky[part, :, None], lifted, haze)

    def seen(self, x: Floats, y: Floats, z: Floats) -> np.ndarray:
        aside, forward = x - self._lens.eye[0], y - self._lens.eye[1]
        away = np.hypot(aside, forward)
        turn = (np.arctan2(aside, -forward) - self._lens.turn + math.pi) % (2 * math.pi) - math.pi
        angle = np.arctan((z - self._lens.eye[2]) / np.maximum(away, 1))
        rows, columns = self._seen.away.shape
        (first, last), (start, end) = self._seen.directions, self._seen.angles
        column = np.clip((turn - first) / (last - first) * columns, 0, columns - 1).astype(int)
        row = np.clip((angle - start) / (end - start) * rows, 0, rows - 1).astype(int)
        # A little slack: what stands on the ground is never hidden by its own cell.
        reach = self._seen.away[np.minimum(row + 2, rows - 1), column] * 1.012 + 25
        return np.asarray(away <= reach)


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

    def seen(self, x: Floats, y: Floats, z: Floats) -> np.ndarray:
        return np.ones(len(x), bool)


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
    seen = _look_out(lens, heights, grid, _reach_of(style, pose.distance), _COARSE)
    under = _ground_under(lens, seen, grid, style)
    shown = under.haze < _LOST
    covers = seen.away[shown] / pose.focal * _CALMER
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
