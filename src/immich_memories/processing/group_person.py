"""One person through their pictures: a cut on each beat, and they never leave their place.

Every picture is laid so that the person has one height and one spot on the screen, whole and never
cut. A photo fills an upright screen; what it leaves free at the sides of a wide one is its own
blur, as behind any photo of another shape than the film's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from immich_memories.photos.body_outlines import AT_THE_BOTTOM, Body
from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.group_grids import UPRIGHT, frame_of
from immich_memories.processing.group_scene import (
    Crop,
    Ground,
    GroupMoments,
    MainPicture,
    Moment,
    Place,
    Pose,
    ScenePicture,
    placed,
)

__all__ = ["BODIES", "Framed", "Stand", "one_person", "shown_on", "stand_for"]

# On the unit: where the person is on each picture, by its asset, as left, top, right and bottom.
BODIES = "bodies"
# A person is at least this much of the screen's height, and never touches both its edges.
_HEIGHTS = np.arange(0.5, 0.965, 0.01)
_TOPS = np.linspace(0.0, 1.0, 21)
_MIDDLES = np.linspace(0.35, 0.65, 13)
# Rather no higher than this: nearer, the head and the feet are at the screen's edges.
_COMFORTABLE = 0.92
_ROUNDING = 1e-6
# The films that show it. A wide one can: its upright photos then have their blur on both sides.
_FRAMES = frozenset({UPRIGHT})


def shown_on(canvas: tuple[float, float]) -> bool:
    """Whether a film of this size shows a run of its person."""
    return frame_of(canvas) in _FRAMES


@dataclass(frozen=True, slots=True)
class Framed:
    """A photo's width over its height, and the person on it."""

    aspect: float
    body: Body


@dataclass(frozen=True, slots=True)
class Stand:
    """Where the person is on the screen, in shares of it: their top, height and middle."""

    top: float
    height: float
    middle: float

    def pose(self, index: int, one: Framed, canvas: tuple[float, float]) -> Pose:
        """The whole photo, laid so that its person stands here."""
        high = canvas[1] * self.height / one.body.height
        wide = high * one.aspect
        return Pose(
            index,
            canvas[0] * self.middle + wide * (0.5 - one.body.middle),
            canvas[1] * self.top + high * (0.5 - one.body.top),
            wide,
            high,
            0.0,
            1.0,
            Crop(),
        )


def stand_for(pictures: Sequence[Framed], canvas: tuple[float, float]) -> Stand | None:
    """The one place the person can have on all of these pictures; None when there is none.

    A photo covers the whole of an upright screen, and the whole height of a wide one: there its
    sides may show its blur, and the place that shows the least is taken.
    """
    heights, tops, middles = np.meshgrid(_HEIGHTS, _TOPS, _MIDDLES, indexing="ij")
    # The top is a share of the room the person leaves; one a photo cuts off stands on the bottom.
    cut = any(one.body.cut for one in pictures)
    tops = (1 - heights) * (1.0 if cut else tops)
    wide = canvas[0] >= canvas[1]
    fits = np.ones(heights.shape, bool)
    bare = np.zeros(heights.shape)
    for one in pictures:
        body, tall = one.body, heights / one.body.height
        above = tops - body.top * tall
        below = above + tall
        across = tall * one.aspect * canvas[1] / canvas[0]
        left = middles - body.middle * across
        right = left + across
        covers = (above <= _ROUNDING) & (below >= 1 - _ROUNDING)
        if not wide:
            covers &= (left <= _ROUNDING) & (right >= 1 - _ROUNDING)
        on_screen = (left + body.left * across >= 0) & (left + body.right * across <= 1)
        fits &= covers & on_screen
        shown = np.clip(np.minimum(below, 1) - np.maximum(above, 0), 0, 1)
        bare += 1 - shown * np.clip(np.minimum(right, 1) - np.maximum(left, 0), 0, 1)
    if not fits.any():
        return None
    # Beside the least blur, the person rather in the middle.
    too_near = np.maximum(0, heights - _COMFORTABLE) * 10 * len(pictures)
    worth = np.where(fits, bare + too_near + 0.01 * abs(middles - 0.5), np.inf)
    best = np.unravel_index(int(worth.argmin()), worth.shape)
    return Stand(float(tops[best]), float(heights[best]), float(middles[best]))


@dataclass(frozen=True, slots=True)
class _OnePerson:
    poses: tuple[Pose, ...]
    starts: tuple[float, ...]
    seconds: float

    @property
    def grounds(self) -> tuple[Ground, ...]:
        return tuple(Ground(pose.index) for pose in self.poses)

    @property
    def places(self) -> tuple[Place, ...]:
        return placed(self.poses)

    @property
    def stands(self) -> tuple[float, float]:
        return self.starts[-1], self.seconds

    @property
    def alone(self) -> tuple[float, float]:
        return 0.0, self.starts[1]

    def at(self, t: float) -> Moment:
        # A cut shows on the frame nearest to its beat.
        number = max(n for n, start in enumerate(self.starts) if n == 0 or start <= t + FRAME / 2)
        return Moment((self.poses[number],), ground=number)


def one_person(
    canvas: tuple[float, float],
    pictures: Sequence[ScenePicture],
    moments: GroupMoments,
    look: Mapping[str, Any],
    photo: MainPicture,
) -> _OnePerson:
    """The pictures in the order they were taken, which `photo` starts, one to each beat."""
    if photo.index or len(moments.beats) != len(pictures) - 1:
        raise ValueError("A run of one person needs a beat for each picture")
    framed = [Framed(row.aspect, _body(look[BODIES][row.key])) for row in pictures]
    stand = stand_for(framed, canvas)
    if stand is None:
        raise ValueError("The person has no one place on these pictures")
    poses = tuple(stand.pose(n, one, canvas) for n, one in enumerate(framed))
    return _OnePerson(poses, (0.0, *moments.beats), moments.seconds)


def _body(box: Sequence[float]) -> Body:
    left, top, right, bottom = box
    return Body(left, top, right, bottom, bottom > AT_THE_BOTTOM, b"")
