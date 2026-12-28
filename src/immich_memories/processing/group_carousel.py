"""The carousel: one large card at a time, its neighbours showing at both edges.

It moves on two beats a card. The group's photo is the last card, and opens to the full screen
while the others are pushed out. On a wide or square film every card has about the shape of its
picture, and they stand as far apart as that needs.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from immich_memories.processing.group_curves import FRAME, Move, between, curve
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
    crops_to,
    placed,
)

__all__ = ["carousel"]

# Pixels of a screen 1080 wide: a card, and from one card to the next.
_WIDTH, _HEIGHT, _STEP = 820.0, 1240.0, 890.0
# The same on a wide and on a square film: the largest a card gets, its narrowest and widest shape,
# and the space between two.
_LARGEST = {WIDE: (1240.0, 820.0), SQUARE: (860.0, 760.0)}
_SHAPES, _BETWEEN = (0.66, 1.52), 70.0
_ROUND, _ROUND_MAIN = 54 / 820, 70 / 1080
_SHADOW, _SOFT, _DARK = 16.0, 26 / 410, 0.4
# A card on its way to the edge gets smaller and darker by this share.
_SMALLER, _DARKER = 0.12, 0.12
# How far the others are pushed out while the photo opens.
_PUSHED = 600.0
_FORWARD, _PAST = 18 * FRAME, 6 * FRAME
_MELTS = 0.94
_ROOM_FOR_SHADOW = 120.0


@dataclass(frozen=True, slots=True)
class _Card:
    """A card's place in the pictures, the part of it that shows, and how it moves differently:
    it follows this much later, and leans this much at the edge. `size` is its own, and `along`
    how far its middle is from the first card's on a wide or square film."""

    index: int
    crop: Crop
    late: float
    lean: float
    size: tuple[float, float] = (_WIDTH, _HEIGHT)
    along: float | None = None


@dataclass(frozen=True, slots=True)
class _Carousel:
    canvas: tuple[float, float]
    cards: tuple[_Card, ...]
    steps: tuple[Move, ...]
    way: float
    photo: MainPicture
    forward: Move
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return tuple(Ground(card.index) for card in self.cards)

    @property
    def places(self) -> tuple[Place, ...]:
        middle = [self._card(place, 0.0, 0.0) for place in range(len(self.cards))]
        return placed(middle)

    @property
    def stands(self) -> tuple[float, float]:
        return self.steps[-1].end, self.forward.start

    @property
    def alone(self) -> tuple[float, float]:
        return self.forward.end, math.inf

    def _along(self, t: float) -> float:
        return sum(step.at(t) for step in self.steps)

    def at(self, t: float) -> Moment:
        # Its slow move is under way as it opens, and just goes on where it lands.
        since = self.forward.start
        photo = self.photo.alone(t - since, self.seconds - since)
        if t >= self.forward.end:
            return Moment((), alone=1.0, photo=photo)
        near = min(1.0, self.forward.at(t))
        last = len(self.cards) - 1
        middle = max(0.0, min(last, self._along(t)))
        poses = []
        for place in sorted(range(last + 1), key=lambda n: -abs(n - middle)):
            off = place - self._along(t - self.cards[place].late)
            if self._shows(place, off, near):
                opens = place == last and near > 0
                poses.append(self._opening(near, photo) if opens else self._card(place, off, near))
        alone = max(0.0, (near - _MELTS) / (1 - _MELTS))
        return Moment(tuple(poses), ground=middle, alone=alone, photo=photo)

    def _shows(self, place: int, off: float, near: float) -> bool:
        if self.cards[place].along is None:
            return abs(off) <= 1.7
        pose = self._card(place, off, near)
        reach = (pose.width + abs(math.sin(math.radians(pose.angle))) * pose.height) / 2
        return abs(pose.x - self.canvas[0] / 2) <= self.canvas[0] / 2 + reach + _ROOM_FOR_SHADOW

    def _away(self, place: int, off: float) -> float:
        """How far a card is from the middle when the carousel is `off` cards from it."""
        along = [card.along or 0.0 for card in self.cards]
        at = place - off
        # Past an end, a card still springs back from as far as its neighbour is.
        first = max(0, min(len(along) - 2, math.floor(at)))
        here = along[first] + (at - first) * (along[first + 1] - along[first])
        return along[place] - here

    def _card(self, place: int, off: float, near: float) -> Pose:
        card, away = self.cards[place], abs(off)
        width = card.size[0] * (1 - _SMALLER * min(1.0, away))
        steps = off * _STEP if card.along is None else self._away(place, off)
        x = steps * (1 - 0.02 * away) + off * _PUSHED * near
        return Pose(
            card.index,
            self.canvas[0] / 2 + self.way * x,
            self.canvas[1] / 2,
            width,
            width * card.size[1] / card.size[0],
            card.lean * min(1.0, away),
            1.0,
            card.crop,
            width * (_ROUND_MAIN if place == len(self.cards) - 1 else _ROUND),
            Shadow(0.0, _SHADOW, width * _SOFT, _DARK),
            light=1 - _DARKER * min(1.0, away),
        )

    def _opening(self, near: float, photo: Pose) -> Pose:
        """The photo on the way to where it lies exactly over itself full screen."""
        pose = self._card(len(self.cards) - 1, 0.0, 0.0)
        x, y, full = photo.under(pose.crop)
        card = self.cards[-1].size
        width = between(card[0], full, near)
        return replace(
            pose,
            x=between(pose.x, x, near),
            y=between(pose.y, y, near),
            width=width,
            height=width * card[1] / card[0],
            radius=width * _ROUND_MAIN,
            shadow=Shadow(0.0, _SHADOW, width * _SOFT, _DARK * (1 - near)),
        )


def carousel(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _Carousel:
    """The carousel of these pictures, `photo` last. The first card is there from the start, each
    other one comes on its beat."""
    if moments.alone_at is None or len(moments.beats) != len(pictures) - 1:
        raise ValueError("A carousel needs a beat for each card, and one for its photo to open")
    rng = random.Random(int(look["seed"]))
    sizes = [_size(canvas, picture) for picture in pictures]
    crops = crops_to(pictures, [width / height for width, height in sizes])
    order = [n for n in range(len(pictures)) if n != photo.index] + [photo.index]
    steps = tuple(
        Move(beat - rng.uniform(13, 17) * FRAME, beat + rng.uniform(3, 7) * FRAME, curve(rng, 0.03))
        for beat in (*moments.beats[1:], moments.photo_at)
    )
    late = [rng.uniform(0, 2.2) * FRAME for _ in order]
    lean = [rng.choice((-1, 1)) * rng.uniform(1.2, 3.0) for _ in order]
    opens = moments.alone_at
    return _Carousel(
        canvas,
        tuple(
            _Card(n, crops[n], after, leans, sizes[n], along)
            for n, after, leans, along in zip(
                order, late, lean, _side_by_side(canvas, [sizes[n] for n in order]), strict=True
            )
        ),
        steps,
        look["way"],
        photo.from_whole,
        Move(opens - _FORWARD, opens + _PAST, curve(rng, 0)),
        moments.seconds,
    )


def _size(canvas: tuple[float, float], picture: ScenePicture) -> tuple[float, float]:
    """A card's width and height: always the same on an upright film, else about its picture's
    shape."""
    frame = frame_of(canvas)
    if frame == UPRIGHT:
        return _WIDTH, _HEIGHT
    shape = min(_SHAPES[1], max(_SHAPES[0], picture.aspect))
    width = min(_LARGEST[frame][0], _LARGEST[frame][1] * shape)
    return width, width / shape


def _side_by_side(
    canvas: tuple[float, float], sizes: Sequence[tuple[float, float]]
) -> list[float | None]:
    """How far the middle of each card is from the first one's, None where all steps are alike."""
    if frame_of(canvas) == UPRIGHT:
        return [None] * len(sizes)
    along: list[float | None] = [0.0]
    at = 0.0
    for before, after in pairwise(sizes):
        at += (before[0] + after[0]) / 2 + _BETWEEN
        along.append(at)
    return along
