"""The wall: opens on its photo, pulls back, and an even grid of pictures settles around it.

The photo is one of the pictures in the middle of the grid, seen from so near that it fills the
screen. The others settle one after another while the view pulls back, then the wall stands still
to the end.

On a wide or square film the photo first stands exactly as the film shows it, whatever shape its
place has, and melts into its place as the view starts to pull back.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_curves import FRAME, Move, between, curve
from immich_memories.processing.group_grids import UPRIGHT, WALL, Grid, frame_of, whole_grid
from immich_memories.processing.group_scene import (
    Crop,
    FacesCut,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    Shadow,
    crop_to,
    crop_to_head,
)

__all__ = ["HEADS", "wall"]

# The option of a wall of one person's face: where their head is on each picture, by its id, as
# left, top, right and bottom of their face in shares of it.
HEADS = "heads"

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
# On a wide or square film: how far the view has pulled back when the photo is all in its place.
_MELTS = 0.05


@dataclass(frozen=True, slots=True)
class _Settles:
    """How a picture settles: from a lean and a size of its own."""

    move: Move
    turn: float
    size: float


@dataclass(frozen=True, slots=True)
class _Wall:
    canvas: tuple[int, int]
    grid: Grid
    # Where each place is, in columns and rows from the middle.
    spots: tuple[tuple[float, float], ...]
    # Which picture each place of the grid has, row by row, and the part of it that shows.
    order: tuple[int, ...]
    crops: tuple[Crop, ...]
    main: int
    settles: dict[int, _Settles]
    drift: Move
    pull: Move
    photo: MainPicture
    # From how near the wall is first seen. On a wide or square film that is with the photo's place
    # exactly over the photo on a screen of its own: `starts` is where its middle is then, from the
    # middle of the screen.
    near: float
    starts: tuple[float, float] | None = None
    # What the photo's place shows in the end, where that is nearer than all it can.
    closes: Crop | None = None

    @property
    def _gap(self) -> float:
        return _GAP * min(self.canvas) / 1080

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(),)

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
        near = math.exp(between(math.log(self.near), 0.0, pulled))
        drifts = 1.0 if self.starts else 1 + _DRIFT * (1 - self.drift.at(t))
        near *= drifts
        # The view goes from the photo to the middle of the wall.
        back = min(1.0, max(0.0, (1 / near - 1 / self.near) / (1 - 1 / self.near)))
        poses = [self._pose(place, near, back, t) for place in range(len(self.order))]
        shown = tuple(
            self._moving(pose, t, drifts, pulled) if place == self.main else pose
            for place, pose in enumerate(poses)
            if pose is not None
        )
        if self.starts is None:
            return Moment(shown)
        alone = 1.0 if t <= self.pull.start else max(0.0, 1 - pulled / _MELTS)
        return Moment(shown, alone=alone, photo=self.photo.alone(t, self.pull.end))

    def _moving(self, pose: Pose, t: float, drifts: float, pulled: float) -> Pose:
        """The photo in its place with its own slow move, which goes on under the pull and ends on
        all of its place."""
        moved = self.photo.moved(t, self.pull.end)
        if self.starts is None:
            # The photo itself doesn't draw back with its place: only its own slow move shows.
            held = Crop(width=drifts / (1 + _DRIFT), height=drifts / (1 + _DRIFT))
            seen = pose.crop.part(moved.part(held).towards(Crop(), pulled))
        else:
            seen = self.photo.also(pose.crop, moved).towards(pose.crop, pulled)
        return replace(pose, crop=seen.towards(self.closes, pulled) if self.closes else seen)

    def _pose(self, place: int, near: float, back: float, t: float) -> Pose | None:
        width, height = self.canvas
        across = width / self.grid.columns * _WHOLE * near
        down = height / self.grid.rows * _WHOLE * near
        (x, y), (main_x, main_y) = self.spots[place], self.spots[self.main]
        x = width / 2 + (x - main_x * (1 - back)) * across
        y = height / 2 + (y - main_y * (1 - back)) * down
        if self.starts is not None:
            x, y = x + self.starts[0] * (1 - back), y + self.starts[1] * (1 - back)
        span = self.grid.span if place == self.main else 1
        if span > 1:
            across *= span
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
        shape = _shape(self.canvas, self.grid, span)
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


def _shape(canvas: tuple[int, int], grid: Grid, span: int = 1) -> float:
    """Width over height of a place, or of so many side by side."""
    gap = _GAP * min(canvas) / 1080
    across = canvas[0] / grid.columns
    return (across * span - gap if span > 1 else across - gap) / (canvas[1] / grid.rows - gap)


def _as_the_film_shows_it(
    canvas: tuple[int, int], grid: Grid, crop: Crop, photo: MainPicture
) -> tuple[float, tuple[float, float]]:
    """From how near the photo's place lies exactly over the photo on a screen of its own, and
    where its middle then is, from the middle of the screen."""
    x, y, width = photo.whole.under(crop)
    place = canvas[0] / grid.columns * _WHOLE * grid.span
    near, gap = width / place, _GAP * min(canvas) / 1080
    # The space between two pictures grows less than they do, so this settles at once.
    for _ in range(8):
        near = (width + gap * near**0.8) / place
    return near, (x - canvas[0] / 2, y - canvas[1] / 2)


def wall(
    canvas: tuple[int, int],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: Mapping[str, Any],
    photo: MainPicture,
    cells: str = UPRIGHT,
) -> _Wall:
    """The wall of these pictures around `photo`. The view pulls back from the first beat to the
    last. Raises `FacesCut` for pictures whose faces the grid would cut.

    With `HEADS` in its look every place shows that person's head from near, and the photo closes
    in on theirs while the view pulls back."""
    frame = frame_of(canvas)
    grid = whole_grid(WALL, len(pictures), frame, cells)
    if grid is None or grid.pictures != len(pictures):
        raise ValueError("A wall has no empty place and no picture too many")
    columns, rows = grid.columns, grid.rows
    rng = random.Random(int(look["seed"]))
    crops = [
        crop_to(picture, _shape(canvas, grid, grid.span if index == photo.index else 1))
        for index, picture in enumerate(pictures)
    ]
    closes = None
    for index, picture in enumerate(pictures):
        head = look.get(HEADS, {}).get(picture.key)
        if head is None:
            continue
        span = grid.span if index == photo.index else 1
        across = canvas[0] / columns * _WHOLE * span
        x1, y1, x2, y2 = head
        near_crop = crop_to_head(
            picture, FaceBox(x1, y1, x2, y2, named=True), _shape(canvas, grid, span), across
        )
        if index == photo.index:
            closes = near_crop
        else:
            crops[index] = near_crop
    if cut := [index for index, crop in enumerate(crops) if crop is None]:
        raise FacesCut(cut)

    spots = _spots(grid, rng)

    main, others = _nearest_first(spots, grid, rng)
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
    order = tuple(shown[place] for place in range(len(spots)))
    near, starts = max(columns, rows) * _NEAR, None
    if frame != UPRIGHT and (crop := crops[photo.index]) is not None:
        near, starts = _as_the_film_shows_it(canvas, grid, crop, photo)
    return _Wall(
        canvas,
        grid,
        spots,
        order,
        tuple(crop for index in order if (crop := crops[index]) is not None),
        main,
        settles,
        Move(-4 * FRAME, first + 10 * FRAME),
        pull,
        photo,
        near,
        starts,
        closes,
    )


def _nearest_first(
    spots: Sequence[tuple[float, float]], grid: Grid, rng: random.Random
) -> tuple[int, list[int]]:
    """The photo's place, and the others from the middle outwards: the pictures nearest to the
    photo in time are nearest on the wall."""

    def off_middle(place: int) -> tuple[float, float]:
        return abs(spots[place][1]), abs(spots[place][0])

    nearest = sorted(
        range(len(spots)),
        key=lambda place: sum(off**2 for off in off_middle(place)) + 0.01 * place,
    )
    # The one place of its size is the first of them.
    main = 0
    if grid.span == 1:
        main = rng.choice([place for place in nearest if max(off_middle(place)) <= 0.6])
    return main, [place for place in nearest if place != main]


def _spots(grid: Grid, rng: random.Random) -> tuple[tuple[float, float], ...]:
    """Where every place is, row by row, in columns and rows from the middle. The one that is as
    wide as several comes first, about in the middle."""
    columns, rows = grid.columns, grid.rows
    middle = (columns - 1) / 2, (rows - 1) / 2
    every = [
        (column - middle[0], row - middle[1]) for row in range(rows) for column in range(columns)
    ]
    if grid.span == 1:
        return tuple(every)
    near = [
        (column, row)
        for row in range(rows)
        for column in range(columns - grid.span + 1)
        if abs(row - middle[1]) <= 0.5 and abs(column + (grid.span - 1) / 2 - middle[0]) <= 0.5
    ]
    column, row = rng.choice(near)
    taken = {(column + n - middle[0], row - middle[1]) for n in range(grid.span)}
    main = (column + (grid.span - 1) / 2 - middle[0], row - middle[1])
    return (main, *(spot for spot in every if spot not in taken))
