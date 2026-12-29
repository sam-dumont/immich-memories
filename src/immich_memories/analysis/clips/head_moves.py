"""How fast the people in a video get about: their heads, followed against the background.

A head is found in every picture, a tenth of a second apart, and joined to the nearest one before
it. What the background moved in that time is taken off, so a turning camera is nobody's action.
Speeds are in the head's own heights, which say the same about somebody near and somebody far.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from immich_memories.photos.face_detector import SeenFace

__all__ = ["RATE", "HeadMove", "head_moves"]

# Pictures a second the measurement reads.
RATE = 10
# Pixels between the points the background is measured at, and off the picture's edge.
_GRID, _EDGE = 12, 8
# A head is the same one this near, in its own heights, this much larger at most, and this many
# pictures later.
_NEAR, _LARGER, _LATER = 1.6, 1.8, 2
# Pictures its travel is measured over. A small head's box trembles by a pixel or two from one to
# the next, which looks fast; over a few of them only somebody who gets about has come far.
_OVER = 4


@dataclass(frozen=True, slots=True)
class HeadMove:
    """One head in one picture: `speed` in its own heights a second, `height` as a share of the
    picture's. `x` and `y` are its middle, as shares of the picture, and `who` is the same number
    for as long as the head was followed."""

    who: int
    picture: int
    speed: float
    height: float
    x: float
    y: float


@dataclass(slots=True)
class _Head:
    """A head and where it was in the pictures before, all as the background lies in this one."""

    height: float
    path: list[tuple[int, np.ndarray]]
    who: int

    @property
    def picture(self) -> int:
        return self.path[-1][0]

    @property
    def spot(self) -> np.ndarray:
        return self.path[-1][1]


def head_moves(
    pictures: np.ndarray, faces: Callable[[np.ndarray], Sequence[SeenFace]]
) -> list[HeadMove]:
    """The moves of every head that could be followed in these colour pictures, in order."""
    rows, columns = pictures.shape[1:3]
    moves: list[HeadMove] = []
    seen: list[_Head] = []
    before, anyone = None, itertools.count()
    flow = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    for number, picture in enumerate(pictures):
        grey = cv2.resize(
            cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY),
            (columns // 2, rows // 2),
            interpolation=cv2.INTER_AREA,
        )
        background = None if before is None else _background(flow, before, grey)
        before = grey
        # Without a background to measure against, every head starts anew.
        seen = [] if background is None else [_carried(head, background) for head in seen]
        found = [_seen(face, number, next(anyone)) for face in faces(picture)]
        pairs = _joined(found, seen)
        for head, last in pairs:
            head.path, head.who = [*last.path[-_OVER:], *head.path], last.who
            since, there = head.path[0]
            speed = math.dist(head.spot, there) / head.height * RATE / (number - since)
            x, y = head.spot / (columns, rows)
            high = head.height / rows
            moves.append(HeadMove(head.who, number, speed, high, float(x), float(y)))
        followed = {id(last) for _, last in pairs}
        seen = found + [
            head for head in seen if id(head) not in followed and number - head.picture < _LATER
        ]
    return moves


def _seen(face: SeenFace, number: int, who: int) -> _Head:
    middle = np.array([(face.left + face.right) / 2, (face.top + face.bottom) / 2])
    return _Head(face.bottom - face.top, [(number, middle)], who)


def _carried(head: _Head, background: np.ndarray) -> _Head:
    """The head as if it stood still while the background moved on by one picture."""
    # The background was measured on pictures half the size.
    turn, shift = background[:, :2], background[:, 2] * 2
    path = [(number, turn @ spot + shift) for number, spot in head.path]
    return _Head(head.height, path, head.who)


def _joined(found: Sequence[_Head], seen: Sequence[_Head]) -> list[tuple[_Head, _Head]]:
    """Each head with the one of the pictures before that it is, when both are each other's
    nearest: in a crowd the nearest one is often somebody else."""
    pairs = []
    for head in found:
        last = min(seen, key=lambda one: math.dist(one.spot, head.spot), default=None)
        if last is None or not 1 / _LARGER < head.height / last.height < _LARGER:
            continue
        nearest = min(found, key=lambda one: math.dist(one.spot, last.spot))
        if nearest is head and math.dist(head.spot, last.spot) < _NEAR * last.height:
            pairs.append((head, last))
    return pairs


def _background(flow: cv2.DISOpticalFlow, one: np.ndarray, other: np.ndarray) -> np.ndarray | None:
    """Where most points of a picture went by the next, as a 2x3 matrix; None without one answer."""
    rows, columns = one.shape
    across, down = np.meshgrid(
        np.arange(_EDGE, columns - _EDGE, _GRID), np.arange(_EDGE, rows - _EDGE, _GRID)
    )
    points = np.stack([across.ravel(), down.ravel()], 1).astype(np.float32)
    # OpenCV allocates the flow itself; the stubs don't say it may.
    moved = flow.calc(one, other, None)[down, across].reshape(-1, 2)  # type: ignore[call-overload]
    matrix, _ = cv2.estimateAffinePartial2D(points, points + moved, ransacReprojThreshold=1.0)
    return matrix
