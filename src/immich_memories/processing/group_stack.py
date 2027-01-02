"""Prints drop onto a slowly turning pile. The last one opens onto the film's photo."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from immich_memories.processing.group_curves import Move, between
from immich_memories.processing.group_leans import own_lean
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
    placed,
    turned,
)

__all__ = ["stack"]

# How far from the middle a print can land, and how far it falls, in a 1080p layout.
_OFFSET, _DROP = 36.0, 72.0
_TURN = (12.0, 20.0)


@dataclass(frozen=True, slots=True)
class _Stack:
    prints: tuple[Pose, ...]
    drops: tuple[Move, ...]
    turn: float
    opens: Move
    photo: MainPicture
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return (Ground(self.photo.index),)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.prints)

    @property
    def stands(self) -> tuple[float, float]:
        return self.drops[-1].end, self.opens.start

    @property
    def alone(self) -> tuple[float, float]:
        return self.opens.end, math.inf

    def at(self, t: float) -> Moment:
        photo = self.photo.alone(t - self.opens.end, self.seconds - self.opens.end)
        if t >= self.opens.end:
            return Moment((), alone=1.0, photo=photo)
        angle = self.turn * (min(1.0, t / self.drops[-1].start) - 0.5)
        # A print is visible in full while falling. Nothing comes over it before the next beat.
        poses = [
            self._falling(pose, angle, 1 - drop.at(t))
            for pose, drop in zip(self.prints, self.drops, strict=True)
            if t >= drop.start
        ]
        near = self.opens.at(t)
        if near:
            top = poses[-1]
            poses[-1] = replace(
                top,
                x=between(top.x, photo.x, near),
                y=between(top.y, photo.y, near),
                width=between(top.width, photo.width, near),
                height=between(top.height, photo.height, near),
                angle=top.angle * (1 - near),
                framed=1 - near,
                shadow=Shadow(0, 12, 24, 0.3 * (1 - near)),
            )
        return Moment(tuple(poses), veil=near, photo=photo)

    def _falling(self, pose: Pose, angle: float, lift: float) -> Pose:
        x, y = (side / 2 for side in self.photo.canvas)
        dx, dy = turned(pose.x - x, pose.y - y, angle)
        return replace(
            pose,
            x=x + dx,
            y=y + dy - _DROP * lift,
            angle=pose.angle + angle,
            shadow=Shadow(0, 12 + _DROP * lift, 24 * (1 + lift)),
        )


def _print(
    index: int,
    picture: ScenePicture,
    crop: Crop,
    canvas: tuple[float, float],
    angle: float,
    rng: random.Random,
) -> Pose:
    aspect = picture.aspect * crop.width / crop.height
    width, height = canvas
    dx, dy = turned(_OFFSET, 0, rng.uniform(0, 360))
    # Fit the whole diagonal even at the top of the fall, whatever the angle of the pile.
    diagonal = min(canvas) - 2 * (_OFFSET + _DROP)
    high = diagonal / math.hypot(aspect, 1)
    across = high * aspect
    edge = min(across, high) / 60
    for face in picture.faces:
        box = crop.within(face)
        if (
            box.area
            and min(across * min(box.x1, 1 - box.x2), high * min(box.y1, 1 - box.y2)) < edge
        ):
            raise FacesCut([index])
    return Pose(index, width / 2 + dx, height / 2 + dy, across, high, angle, 1, crop, border=edge)


def stack(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: dict[str, float],
    photo: MainPicture,
) -> _Stack:
    """Drop the extras in date order, then the film's photo, which grows to fill its screen."""
    if moments.alone_at is None or len(moments.beats) != len(pictures) - 1:
        raise ValueError("A stack needs a beat per print and one for the photo to open")
    rng = random.Random(int(look["seed"]))
    turn = look.get("way", rng.choice((-1, 1))) * rng.uniform(*_TURN)
    order = [n for n in range(len(pictures)) if n != photo.index] + [photo.index]
    prints = tuple(
        _print(
            n,
            pictures[n],
            photo.crop if n == photo.index else Crop(),
            canvas,
            (-1) ** n * own_lean(rng, look["tilt"] or 6.0),
            rng,
        )
        for n in order
    )
    beats = (*moments.beats, moments.photo_at, moments.alone_at)
    drops = tuple(Move(start, between(start, end, 1 / 3)) for start, end in pairwise(beats))
    opens = Move(drops[-1].end, moments.alone_at)
    return _Stack(prints, drops, turn, opens, photo.from_whole, moments.seconds)
