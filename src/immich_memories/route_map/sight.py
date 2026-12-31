"""What a camera meets when it looks out over the heights: how far the ground is in every direction,
and where on the frame each hill ends.

It works in angles. A row is an angle up or down, a column a direction, and every column is marched
outwards once: what is lower than something nearer is behind it. A hill's edge is known more finely
than a row, so that it is a smooth line that moves as evenly as the camera does.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from typing import NamedTuple

import cv2
import numpy as np

from immich_memories.route_map.plane import Floats32, Grid
from immich_memories.tracks.line import Floats

__all__ = [
    "ACROSS",
    "EARTH_BENDS",
    "NOWHERE",
    "NO_EDGE",
    "Met",
    "OnGround",
    "Sight",
    "highest_before",
    "meets",
    "on_ground",
    "smooth_edges",
]

# Two columns for each pixel, so that a steep edge is as smooth as a flat one. Each reads the
# ground once, one in the nearer half of the pixel, the other in the further half: seen at a slant,
# a pixel covers more of it from front to back than from side to side.
ACROSS = 2
EARTH_BENDS = 1.27e7
# Steps outwards: as long as a cell, but never more than this share of the way so far, nor so long
# that a crest between two of them is lost by a part of a pixel anybody sees.
_NEAR_SHARE, _PIXELS = 0.017, 4.0
# Past the last cell nothing changes but the haze.
_PAST_SHARE = 0.017
NO_EDGE = -1.0
# Lower than any row.
NOWHERE = -1e9


@dataclass(frozen=True, eq=False)
class Sight:
    """The angles and the directions a frame shows, and the steps a march outwards takes."""

    eye: tuple[float, float, float]
    turn: float
    directions: tuple[float, float]
    angles: tuple[float, float]
    rows: int
    columns: int
    steps: Floats32

    @classmethod
    def over(
        cls,
        eye: Floats,
        turn: float,
        directions: tuple[float, float],
        slopes: tuple[float, float],
        focal: float,
        grid: Grid,
        between: tuple[float, float],
        furthest: float,
        across: int = ACROSS,
    ) -> Sight:
        """Over ground whose lowest and highest places are `between` two heights."""
        (first, last), (lowest, highest) = directions, slopes
        start, end = math.atan(lowest), math.atan(highest)
        x, y, z = (float(at) for at in eye)
        clear = (z - between[1]) / max(-lowest, 0.05) * 0.9
        furthest = min(furthest, _all_met(z - between[0], highest))
        nearest = min(max(60.0, clear), furthest / 2)
        corners = (
            math.hypot(x - grid.x0 - side * grid.cell, y - grid.y0 - down * grid.cell)
            for side in (0, grid.columns)
            for down in (0, grid.rows)
        )
        return cls(
            (x, y, z),
            turn,
            directions,
            (start, end),
            # Rows are even in angle, so near and far keep the same sharpness.
            max(64, int((end - start) * focal * 1.12)),
            max(64, int((last - first) * focal * 1.05)) * across,
            _steps(
                nearest,
                min(max(corners), furthest),
                furthest,
                grid.cell,
                _PIXELS / focal,
            ),
        )

    def turns(self) -> Floats:
        """The direction of each column, clockwise from north."""
        first, last = self.directions
        return self.turn + first + (np.arange(self.columns) + 0.5) / self.columns * (last - first)

    @property
    def a_row(self) -> float:
        """How many rows there are to a radian."""
        start, end = self.angles
        return self.rows / (end - start)

    def row_of(self, slope: np.ndarray) -> np.ndarray:
        """The row, and the part of one, of what rises by so much a metre."""
        return (np.arctan(slope) - self.angles[0]) * np.float32(self.a_row) - np.float32(0.5)


def _all_met(below: float, slope: float) -> float:
    """How far away ground so many metres below the eye is met at the latest, on a frame that looks
    no higher than this slope. The earth bends away under it a little."""
    falls = -slope
    if falls <= 0:
        return math.inf
    falls -= below / falls / EARTH_BENDS
    return below / falls * 1.05 if falls > 0 else math.inf


def _steps(nearest: float, ends: float, furthest: float, cell: float, share: float) -> Floats32:
    parts = [np.array([nearest])]

    def even(until: float, by: float) -> None:
        count = math.ceil((until - parts[-1][-1]) / by)
        if count > 0:
            parts.append(np.linspace(parts[-1][-1], until, count + 1)[1:])

    def growing(until: float, by: float) -> None:
        count = math.ceil(math.log(max(until / parts[-1][-1], 1.0)) / by)
        if count > 0:
            parts.append(np.geomspace(parts[-1][-1], until, count + 1)[1:])

    share = min(share, _NEAR_SHARE)
    growing(min(ends, cell / _NEAR_SHARE), _NEAR_SHARE)
    even(min(ends, cell / share), cell)
    growing(ends, share)
    growing(furthest, _PAST_SHARE)
    return np.concatenate(parts).astype(np.float32)


class Met(NamedTuple):
    """Some columns of a sight: the metres to the ground in the middle of each cell, and the share
    of the cell below the edge of a hill that ends in it, `NO_EDGE` without one."""

    away: Floats32
    edge: Floats32


def meets(sight: Sight, heights: Floats32, grid: Grid, columns: slice) -> Met:
    steps, turns = sight.steps, sight.turns()[columns]
    row = _rows_of(sight, heights, grid, steps[:, None], turns[None])
    highest = row.copy()
    # Between two steps a crest is a little higher than on either.
    before, at, after = row[:-2], row[1:-1], row[2:]
    crest = (at > before) & (at >= after)
    side, rises = at[crest], (after - before)[crest]
    bends = 2 * side - before[crest] - after[crest]
    highest[1:-1][crest] = side + rises * rises / (8 * np.maximum(bends, 1e-6))
    # What is lower than something nearer is behind it.
    for lower, upper in pairwise(highest):
        # Row by row: `accumulate` goes from value to value, in twice the time.
        np.maximum(upper, lower, out=upper)
    return Met(_distances(sight, row, highest), _edges(sight, row, highest))


def _rows_of(
    sight: Sight, heights: Floats32, grid: Grid, away: np.ndarray, turns: np.ndarray
) -> Floats32:
    """The rows on which the ground stands that is so far away in these directions."""
    (x, y, z), cell = sight.eye, grid.cell
    across = (x - grid.x0) / cell - 0.5 + away * (np.sin(turns) / cell)
    down = (y - grid.y0) / cell - 0.5 - away * (np.cos(turns) / cell)
    high = cv2.remap(
        heights,
        across.astype(np.float32),
        down.astype(np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    away = away.astype(np.float32)
    slope = (high - np.float32(z)) / away - away / np.float32(EARTH_BENDS)
    return np.asarray(sight.row_of(slope), np.float32)


def _distances(sight: Sight, row: Floats32, highest: Floats32) -> Floats32:
    rows, (count, columns) = sight.rows, row.shape
    # The first step that reaches each row; the first of them is the one below the frame.
    reached = np.clip(np.floor(highest) + 1, 0, rows).astype(np.int32)
    first = np.full((rows + 1, columns), count, np.int32)
    first[reached[0], np.arange(columns)] = 0
    step, column = np.nonzero(reached[1:] > reached[:-1])
    # From far to near, for the nearest counts.
    first[reached[1:][step, column][::-1], column[::-1]] = step[::-1] + 1
    for upper, lower in pairwise(first[::-1]):
        np.minimum(lower, upper, out=lower)
    first = first[1:]
    there = np.clip(first, 1, count - 1)
    # Places in the flat table: looked up by row and column they take twice as long.
    at = there * columns + np.arange(columns, dtype=np.int32)
    low, high = row.take(at - columns), row.take(at)
    share = np.arange(rows, dtype=np.float32)[:, None] - low
    share /= np.maximum(high - low, np.float32(1e-6))
    np.clip(share, 0, 1, out=share)
    near = sight.steps.take(there - 1)
    away = near + (sight.steps.take(there) - near) * share
    away[first >= count] = sight.steps[-1]
    return np.asarray(away, np.float32)


def _edges(sight: Sight, row: Floats32, highest: Floats32) -> Floats32:
    rows, (count, columns) = sight.rows, row.shape
    # Every step on which more comes into sight, column after column.
    column, step = np.nonzero((highest[1:] > highest[:-1]).T)
    # The one before it in the same column is where the hill in front stands.
    same = np.concatenate([[False], column[1:] == column[:-1]])
    hill = np.where(same, np.concatenate([[0], step[:-1] + 1]), 0)
    # What comes up behind a hill, and what of the last hill stands against the sky.
    behind_one = row[step, column] < highest[step, column]
    final = np.zeros(columns, np.intp)
    final[column] = step + 1
    hill = np.concatenate([hill[behind_one], final])
    step = np.concatenate([step[behind_one], np.full(columns, count - 1)])
    column = np.concatenate([column[behind_one], np.arange(columns)])
    ends = highest[step, column]
    cell = np.floor(ends + 0.5)
    inside = (cell >= 0) & (cell < rows)
    step, column, hill, ends, cell = (each[inside] for each in (step, column, hill, ends, cell))
    behind = np.append(sight.steps[1:], np.inf)[step]
    # Of several in one cell the one that hides the most.
    order = np.argsort(behind / sight.steps[hill], kind="stable")
    edge = np.full((rows, columns), NO_EDGE, np.float32)
    edge[cell[order].astype(np.int32), column[order]] = (ends - cell + 0.5)[order]
    return edge


def smooth_edges(shown: np.ndarray, edge: Floats32) -> None:
    """In place: each cell in which a hill ends gets some of what is before it and some of what is
    behind it, instead of all of the one its middle shows."""
    row, column = np.nonzero(edge != NO_EDGE)
    share = edge[row, column]
    # The middle shows the hill, or what is behind it: the cell beside it has the other one.
    front, back = np.where(share >= 0.5, (row, row + 1), (row - 1, row))
    front, back = np.maximum(front, 0), np.minimum(back, len(shown) - 1)
    share = share[:, None]
    mixed = shown[front, column] * share + shown[back, column] * (1 - share)
    shown[row, column] = np.rint(mixed) if shown.dtype == np.uint8 else mixed


# A hill has to hide this many rows of what lies on the ground before that counts as hidden.
_HIDES_ROWS = 1.0


class OnGround(NamedTuple):
    """Where places lie from a sight: the row up to which a hill hides none of it, its direction,
    and how many metres away it is."""

    row: Floats
    turns: Floats
    away: Floats


def on_ground(sight: Sight, x: Floats, y: Floats, z: Floats) -> OnGround:
    aside, forward = x - sight.eye[0], y - sight.eye[1]
    away = np.maximum(np.hypot(aside, forward), 1.0)
    row = np.asarray(sight.row_of((z - sight.eye[2]) / away - away / EARTH_BENDS), float)
    return OnGround(row + _HIDES_ROWS, np.arctan2(aside, -forward), away)


def highest_before(sight: Sight, heights: Floats32, grid: Grid, places: OnGround) -> Floats:
    """The highest row the ground reaches before each of these places."""
    before = places.away
    steps = sight.steps[: max(1, int(np.searchsorted(sight.steps, before.max(initial=0))))]
    highest = np.empty(len(before))
    for some in range(0, len(before), 512):
        part = slice(some, some + 512)
        row = _rows_of(sight, heights, grid, steps[:, None], places.turns[None, part])
        row[steps[:, None] >= before[None, part]] = NOWHERE
        highest[part] = row.max(axis=0)
    return highest
