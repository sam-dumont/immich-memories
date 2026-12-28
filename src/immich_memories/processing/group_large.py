"""Large and small: the photo becomes a large print in the middle, and small ones land around it.

They land two beats apart, each in a place of its own, and stay. Where they go follows how many
there are, so no corner looks forgotten: over and under the large print on an upright film, at its
sides on a wide one, and at the corners of a square one.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

from immich_memories.processing.group_cloud import framed
from immich_memories.processing.group_curves import FRAME, Move, between, calm
from immich_memories.processing.group_grids import SQUARE, UPRIGHT, WIDE, frame_of
from immich_memories.processing.group_scene import (
    Crop,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    Shadow,
    crop_to,
    crops_to,
    placed,
)

__all__ = ["large_and_small"]

# Pixels of a screen 1080 wide: the large print, one that is wider than high, and one that leaves
# room for fewer than four others.
_LARGE, _LARGE_WIDE, _LARGE_FEW = 690.0, 930.0, 640.0
_LONG, _EDGE_LARGE, _ROUND_LARGE = 1600.0, 18.0, 50.0
# A photo wider than this shows a part of itself on the large print, which would be a low strip.
_WIDEST = 3 / 2
_SMALL, _SHAPE = 400.0, 4 / 5
_EDGE, _ROUND = 12 / 600, 36 / 600
_SOFT_LARGE, _SOFT, _DARK = 44.0, 22 / 300, 0.4
# Where the small ones land: across in shares of the screen, down in pixels from its middle.
_LEFT, _RIGHT, _DOWN = 0.235, 0.765, 660.0
# On a wide and on a square film: the most the large print takes, across and down, and a small one,
# which has about the shape of its picture. They lie over the large one's edge by this share of
# themselves, and stay this far from the edge of the screen.
_MOST_LARGE = {WIDE: (1060.0, 860.0), SQUARE: (660.0, 640.0)}
_MOST_SMALL = {WIDE: (440.0, 430.0), SQUARE: (370.0, 330.0)}
_SHAPES, _OVER, _FROM_EDGE = (3 / 4, 3 / 2), 0.12, 34.0
# With one small picture, the large one moves this far to make room.
_ASIDE = 270.0


@dataclass(frozen=True, slots=True)
class _Lands:
    """Where a small print lands, how it leans, and from where it comes."""

    index: int
    size: tuple[float, float]
    x: float
    y: float
    angle: float
    move: Move
    from_x: float
    from_y: float
    turn: float


@dataclass(frozen=True, slots=True)
class _LargeAndSmall:
    canvas: tuple[float, float]
    aspect: float
    crops: tuple[Crop, ...]
    small: tuple[_Lands, ...]
    middle: tuple[float, float]
    photo: MainPicture
    back: Move

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return Ground(self.photo.index, shown=True), Ground(self.photo.index)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.at(self.stands[0]).poses)

    @property
    def stands(self) -> tuple[float, float]:
        return max(row.move.end for row in self.small), math.inf

    @property
    def alone(self) -> tuple[float, float]:
        return 0.0, self.back.start

    def at(self, t: float) -> Moment:
        way = min(1.0, self.back.at(t))
        full = self.photo.alone(t, self.back.end)
        if way <= 0:
            return Moment((full,))
        left = 1 - min(1.0, way * 3)
        poses = [replace(full, presence=left)] if left > 0 else []
        poses.append(self._large(way, full))
        poses += [self._small(row, t) for row in self.small if t > row.move.start]
        return Moment(tuple(poses), ground=1 - left)

    @property
    def _width(self) -> float:
        frame = frame_of(self.canvas)
        if frame != UPRIGHT:
            return _within(_MOST_LARGE[frame], self.aspect)[0]
        if self.aspect > 1:
            return _LARGE_WIDE
        return _LARGE if len(self.small) >= 4 else _LARGE_FEW

    def _large(self, way: float, photo: Pose) -> Pose:
        x, y, full = photo.under(self.crops[self.photo.index])
        width = math.exp(between(math.log(full * 1.004), math.log(self._width), way))
        drawn = width / (_LONG * min(1.0, self.aspect))
        return Pose(
            self.photo.index,
            between(x, self.middle[0], way),
            between(y, self.middle[1], way),
            width,
            width / self.aspect,
            0.0,
            1.0,
            self.crops[self.photo.index],
            _ROUND_LARGE * drawn,
            Shadow(0.0, 18.0, _SOFT_LARGE * width / self._width, _DARK * way),
            _EDGE_LARGE * drawn,
            framed=framed(way),
        )

    def _small(self, row: _Lands, t: float) -> Pose:
        here = row.move.at(t)
        left = 1 - here
        x, y = self.canvas[0] / 2, self.canvas[1] / 2
        return Pose(
            row.index,
            row.x + (row.x - x) * row.from_x * left * 1.5,
            row.y + (row.y - y) * row.from_y * left,
            row.size[0],
            row.size[1],
            row.angle + row.turn * left,
            min(1.0, here * 3),
            self.crops[row.index],
            row.size[0] * _ROUND,
            Shadow(4.0, 12.0, row.size[0] * _SOFT, _DARK),
            row.size[0] * _EDGE,
        )


def _shape_of_the_large(picture: ScenePicture) -> float:
    """Its own shape, unless it is a panorama; still that one where its people need all of it."""
    if picture.aspect > _WIDEST and crop_to(picture, _WIDEST) is not None:
        return _WIDEST
    return picture.aspect


def _within(most: tuple[float, float], shape: float) -> tuple[float, float]:
    """The largest size of this shape in so much room."""
    width = min(most[0], most[1] * shape)
    return width, width / shape


def _around(
    canvas: tuple[float, float],
    large: tuple[float, float],
    sizes: Sequence[tuple[float, float]],
    side: int,
    hand: int,
) -> tuple[list[tuple[float, float]], float]:
    """Where the small ones land on a wide or square film, and how far the large one moves aside to
    make room for a single one, to the right above 0."""
    wide = frame_of(canvas) == WIDE
    aside = 0.0
    if len(sizes) == 1:
        aside = (_ASIDE if hand == 0 else -_ASIDE) * (1.0 if wide else 0.4)
        corners = [(hand, 0.5)]
    elif len(sizes) == 2:
        corners = [(hand, 0.5), (1 - hand, 0.5)] if wide else [(hand, side), (1 - hand, 1 - side)]
    elif len(sizes) == 3:
        corners = [(hand, side), (1 - hand, 0.5), (hand, 1 - side)]
    else:
        corners = [(hand, side), (1 - hand, 1 - side), (1 - hand, side), (hand, 1 - side)]
    spots = []
    for (across, down), size in zip(corners, sizes, strict=True):
        # As near to the edge as it may, or over the edge of the large one where that is nearer.
        x = min(
            canvas[0] / 2 - size[0] / 2 - _FROM_EDGE,
            large[0] / 2 + size[0] * (0.5 - _OVER) + abs(aside),
        )
        y = canvas[1] / 2 - size[1] / 2 - _FROM_EDGE
        spots.append(
            (canvas[0] / 2 + (2 * across - 1) * x, canvas[1] / 2 + (2 * down - 1) * y * 0.92)
        )
    return spots, aside


def _corners(count: int, side: int, hand: int) -> list[tuple[float, int]]:
    """Across (0, a half or 1) and up or down (0 or 1) for each of the small ones."""
    if count <= 2:
        return [(0.5, side), (0.5, 1 - side)]
    if count == 3:
        return [(hand, side), (0.5, 1 - side), (1 - hand, side)]
    return [(hand, side), (1 - hand, 1 - side), (1 - hand, side), (hand, 1 - side)]


def large_and_small(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _LargeAndSmall:
    """`photo` large in the middle and the others around it, one on each beat."""
    others = [n for n in range(len(pictures)) if n != photo.index]
    if not 1 <= len(others) <= 4 or len(moments.beats) != len(others):
        raise ValueError("One to four small pictures land around a large one, each on its beat")
    rng = random.Random(int(look["seed"]))
    frame = frame_of(canvas)
    upright = frame == UPRIGHT
    sizes = [
        (_SMALL, _SMALL / _SHAPE)
        if upright
        else _within(_MOST_SMALL[frame], min(_SHAPES[1], max(_SHAPES[0], row.aspect)))
        for row in pictures
    ]
    shapes = [_SHAPE if upright else width / height for width, height in sizes]
    shapes[photo.index] = aspect = _shape_of_the_large(pictures[photo.index])
    crops = crops_to(pictures, shapes)
    settles = moments.photo_at
    back = Move(settles - 14 * FRAME, settles + 8 * FRAME, calm(rng))
    side, hand = rng.choice((0, 1)), rng.choice((0, 1))
    aside = (_ASIDE if side == 0 else -_ASIDE) if len(others) == 1 else 0.0
    leans = 1 if look["tilt"] > 0 else -1
    across = {0: _LEFT, 0.5: 0.5, 1: _RIGHT}
    small = []
    corners = _corners(len(others), side, hand)
    middle = canvas[0] / 2, canvas[1] / 2 + aside
    spots: list[tuple[float, float]] = []
    if not upright:
        large = _within(_MOST_LARGE[frame], aspect)
        spots, sideways = _around(canvas, large, [sizes[n] for n in others], side, hand)
        middle = canvas[0] / 2 + sideways, canvas[1] / 2
    for number, (index, beat) in enumerate(zip(others, moments.beats, strict=True)):
        if upright:
            column, row = corners[number]
            x = canvas[0] * across[column] + rng.uniform(-16, 16)
            y = canvas[1] / 2 + (_DOWN if row else -_DOWN) + aside * 0.35 + rng.uniform(-34, 34)
        else:
            x = spots[number][0] + rng.uniform(-14, 14)
            y = spots[number][1] + rng.uniform(-16, 16)
        lean = abs(look["tilt"]) * 0.75 + rng.uniform(0, 2.2)
        angle = lean * leans * (1 if number % 2 == 0 else -1)
        move = Move(beat - rng.uniform(12, 16) * FRAME, beat + rng.uniform(5, 9) * FRAME, calm(rng))
        comes = rng.uniform(0.5, 1.3), rng.uniform(0.05, 0.45), rng.uniform(-9, 9)
        small.append(_Lands(index, sizes[index], x, y, angle, move, *comes))
    return _LargeAndSmall(
        canvas,
        aspect,
        tuple(crops),
        tuple(small),
        middle,
        photo,
        back,
    )
