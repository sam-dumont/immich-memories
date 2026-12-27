"""The wall: opens on its photo, pulls back, and an even grid of pictures settles around it.

The photo is one of the pictures in the middle of the grid, seen from so near that it fills the
screen. The others settle one after another while the view pulls back, then the wall stands still
to the end.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

from immich_memories.processing.group_curves import FRAME, Move, between, curve
from immich_memories.processing.group_grids import WALL, whole_grid
from immich_memories.processing.group_scene import (
    Crop,
    FacesCut,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    Shadow,
    crop_to,
)

__all__ = ["wall"]

# The space between two pictures, in pixels of a screen 1080 wide, like the shadow's place.
_GAP = 14.0
# How much of the screen the whole wall takes; the rest is a thin border.
_WHOLE = 0.955
# From how near the wall is first seen: a picture then covers a little more than the screen.
_NEAR = 1.06
# The photo's place draws back by this much before the view pulls back, and its edges show.
_DRIFT = 0.035
# How round the corners are and how soft the shadow, in shares of the picture's width.
_ROUND_MAIN, _ROUND = 34 / 810, 24 / 540
_SOFT = 14 / 270


@dataclass(frozen=True, slots=True)
class _Settles:
    """How a picture settles: from a lean and a size of its own."""

    move: Move
    turn: float
    size: float


@dataclass(frozen=True, slots=True)
class _Wall:
    canvas: tuple[int, int]
    grid: tuple[int, int]
    # Which picture each place of the grid has, row by row, and the part of it that shows.
    order: tuple[int, ...]
    crops: tuple[Crop, ...]
    main: int
    settles: dict[int, _Settles]
    drift: Move
    pull: Move
    photo: MainPicture

    @property
    def _near(self) -> float:
        return max(self.grid) * _NEAR

    @property
    def _gap(self) -> float:
        return _GAP * min(self.canvas) / 1080

    def _from_middle(self, place: int) -> tuple[float, float]:
        columns, rows = self.grid
        return place % columns - (columns - 1) / 2, place // columns - (rows - 1) / 2

    @property
    def places(self) -> tuple[Place, ...]:
        poses = {pose.index: pose for pose in self.at(self.stands[0]).poses}
        rows = [poses[index] for index in sorted(poses)]
        return tuple(Place(row.x, row.y, row.width, row.height, row.crop) for row in rows)

    @property
    def stands(self) -> tuple[float, float]:
        return max(self.pull.end, *(row.move.end for row in self.settles.values())), math.inf

    @property
    def alone(self) -> tuple[float, float]:
        return 0.0, self.pull.start

    def at(self, t: float) -> Moment:
        pulled = min(1.0, self.pull.at(t))
        near = math.exp(between(math.log(self._near), 0.0, pulled))
        drifts = 1 + _DRIFT * (1 - self.drift.at(t))
        near *= drifts
        # The view goes from the photo to the middle of the wall.
        back = min(1.0, max(0.0, (1 / near - 1 / self._near) / (1 - 1 / self._near)))
        # The photo itself doesn't draw back with its place: only its own slow move shows. That goes
        # on under the pull, which ends on all of its place.
        held = Crop(width=drifts / (1 + _DRIFT), height=drifts / (1 + _DRIFT))
        moved = self.photo.moved(t, self.pull.end).part(held).towards(Crop(), pulled)
        poses = [self._pose(place, near, back, t) for place in range(len(self.order))]
        return Moment(
            tuple(
                replace(pose, crop=pose.crop.part(moved)) if place == self.main else pose
                for place, pose in enumerate(poses)
                if pose is not None
            )
        )

    def _pose(self, place: int, near: float, back: float, t: float) -> Pose | None:
        width, height = self.canvas
        across = width / self.grid[0] * _WHOLE * near
        down = height / self.grid[1] * _WHOLE * near
        (x, y), (main_x, main_y) = self._from_middle(place), self._from_middle(self.main)
        x = width / 2 + (x - main_x * (1 - back)) * across
        y = height / 2 + (y - main_y * (1 - back)) * down
        if abs(x - width / 2) >= (width + across) / 2 or abs(y - height / 2) >= (height + down) / 2:
            return None
        size, turn, presence = across - self._gap * near**0.8, 0.0, 1.0
        if place != self.main:
            settles = self.settles[place]
            here = settles.move.at(t)
            size *= between(settles.size, 1, here)
            turn = settles.turn * (1 - here)
            presence = min(1.0, here * 3)
        if presence <= 0:
            return None
        shape = (width / self.grid[0] - self._gap) / (height / self.grid[1] - self._gap)
        unit = min(self.canvas) / 1080
        return Pose(
            self.order[place],
            x,
            y,
            size,
            size / shape,
            turn,
            presence,
            self.crops[place],
            size * (_ROUND_MAIN if place == self.main else _ROUND),
            Shadow(3 * unit, 6 * unit, size * _SOFT),
        )


def wall(
    canvas: tuple[int, int],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _Wall:
    """The wall of these pictures around `photo`. The view pulls back from the first beat to the
    last. Raises `FacesCut` for pictures whose faces the grid would cut."""
    grid = whole_grid(WALL, len(pictures))
    if grid is None or grid[0] * grid[1] != len(pictures):
        raise ValueError("A wall has no empty place and no picture too many")
    columns, rows = grid
    rng = random.Random(int(look["seed"]))
    gap = _GAP * min(canvas) / 1080
    shape = (canvas[0] / columns - gap) / (canvas[1] / rows - gap)
    crops = [crop_to(picture, shape) for picture in pictures]
    if cut := [index for index, crop in enumerate(crops) if crop is None]:
        raise FacesCut(cut)

    def off_middle(place: int) -> tuple[float, float]:
        return abs(place // columns - (rows - 1) / 2), abs(place % columns - (columns - 1) / 2)

    # From the middle outwards: the pictures nearest to the photo in time are nearest on the wall.
    nearest = sorted(
        range(columns * rows),
        key=lambda place: sum(off**2 for off in off_middle(place)) + 0.01 * place,
    )
    main = rng.choice([place for place in nearest if max(off_middle(place)) <= 0.6])
    others = [place for place in nearest if place != main]
    shown = {main: photo.index} | dict(
        zip(others, (n for n in range(len(pictures)) if n != photo.index), strict=True)
    )
    first, last = moments.beats[0], moments.beats[-1]
    pull = Move(first - 6 * FRAME, last, curve(rng, 0))
    settles = {}
    for place in others:
        start = between(first, last, 0.12) + rng.uniform(0, 0.55) * (last - first)
        move = Move(start, start + rng.uniform(16, 26) * FRAME, curve(rng, 0.05))
        settles[place] = _Settles(move, rng.uniform(-9, 9), rng.uniform(0.72, 0.88))
    order = tuple(shown[place] for place in range(columns * rows))
    return _Wall(
        canvas,
        grid,
        order,
        tuple(crop for index in order if (crop := crops[index]) is not None),
        main,
        settles,
        Move(-4 * FRAME, first + 10 * FRAME),
        pull,
        photo,
    )
