"""One map of a route, frame by frame: where the marker is, and where the camera looks from.

A map stands between two shots of a film. The shot before shrinks to the place it was taken at, the
marker travels to the place of the next one, all of it stands still long enough to be read, and the
next shot opens from its place. The camera goes with the marker, or pulls back to the whole route:
the marker then rides it from the start of the day to its finish.

How much is seen where the map starts follows from the way the marker has to go: it crosses half a
frame's width a second, however long that way is.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass, replace
from typing import Self

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.route_map.pace import (
    CLOSEST_M,
    FLIGHT_SECONDS,
    TRAVEL_SECONDS,
    WIDTHS_A_SECOND,
)
from immich_memories.route_map.terrain import Style
from immich_memories.route_map.view import Lens, Pose
from immich_memories.tracks.line import Floats

__all__ = ["HeightAt", "Moment", "Ride"]

# The part of the frame the whole route may fill, as shares from the left, top, right and bottom:
# beside the totals in a wide film, above them in a narrow one.
_ROOM_WIDE, _ROOM_NARROW = (0.40, 0.10, 0.94, 0.88), (0.10, 0.18, 0.90, 0.78)
# Degrees the camera stands beside north, to one side or the other.
_BESIDE_NORTH = (4.0, 14.0)
# How long the lens is, for frames of 1080 pixels on their short side.
_FOCAL_PLAINS, _FOCAL_HILLS = 1650.0, 1500.0
# Metres of free air under the camera, along what it looks at.
_FREE_AIR = 160.0
_ROUTE_POINTS, _ROUNDS = 600, 40
# A camera that goes with the marker looks at the middle of this share of a width, both ways.
_STEADY = 0.12

HeightAt = Callable[[Floats, Floats], Floats]


@dataclass(frozen=True)
class Moment:
    """The way between the places of two shots, in metres along the course, told in `seconds`."""

    starts: float
    ends: float
    seconds: float
    seed: int = 0
    # Ends on the whole route, or stays as close as it started.
    whole: bool = True
    # Seen at an angle, or from straight above.
    tilted: bool = True
    # How long the marker rides.
    travel: float = TRAVEL_SECONDS
    # Where the next shot opens from, None where the marker stops.
    opens: float | None = None


# Degrees: as steep as any part of a frame seen at an angle looks.
_STRAIGHT_DOWN = 84.0


class Ride:
    """A moment on a frame of this size: the marker and the camera, by frame."""

    def __init__(
        self,
        course: Course,
        moment: Moment,
        style: Style,
        size: tuple[int, int],
        fps: float,
        height_at: HeightAt,
        closest: float = CLOSEST_M,
    ) -> None:
        """`closest` is the least a frame's width may cover, in metres: nearer, the ground blurs."""
        self.course = course
        self.moment = moment
        self.fps = fps
        # A length on a beat has half a frame more, which rounding would give away.
        self.frames = max(1, math.floor(moment.seconds * fps + 1e-6))
        self._style, self._size, self._height_at = style, size, height_at
        self._closest = closest
        # When the next shot starts to open, and when everything has come to rest before that.
        self.arrives = moment.seconds - FLIGHT_SECONDS
        self.rests = min(FLIGHT_SECONDS + moment.travel, self.arrives)
        gone = _eased(
            (np.arange(self.frames) / fps - FLIGHT_SECONDS) / max(self.rests - FLIGHT_SECONDS, 0.1)
        )
        self.along = course.paced(moment.starts, moment.ends, gone)
        self.poses = self._poses(gone)

    @property
    def narrowest(self) -> float:
        """The least the frame's width covers in any of its frames, in metres."""
        return min(pose.distance * pose.width / pose.focal for pose in self.poses)

    def standing(self) -> Self:
        """The ride at its end for all of its time: the marker has arrived and nothing moves."""
        still, last = copy(self), min(int(self.arrives * self.fps), self.frames - 1)
        still.along = np.full(self.frames, self.along[last])
        still.poses = [self.poses[last]] * self.frames
        return still

    def _poses(self, gone: Floats) -> list[Pose]:
        """From where the marker sets off, over any slope in the way."""
        lift = 0.0
        # Once more from higher up when the ground stands in the way.
        for _ in range(2):
            close, whole = self._ends(lift)
            if self.moment.whole and whole.distance * whole.width < CLOSEST_M * whole.focal:
                # The camera follows no marker from this close: some of the way would be out of
                # the frame, and all of it can be seen from the start.
                poses = [whole] * self.frames
            elif self.moment.whole:
                poses = [
                    self._leaving(close, whole, float(share), float(along), lift)
                    for share, along in zip(gone, self.along, strict=True)
                ]
            else:
                poses = [self._beside(close, float(along), lift) for along in self.along]
            blocked = max(self._blocked(pose) for pose in poses[:: max(1, self.frames // 12)])
            if blocked <= 0:
                break
            lift += blocked
        return poses

    def _ends(self, lift: float) -> tuple[Pose, Pose]:
        whole = self._whole(lift)
        wide = abs(self.moment.ends - self.moment.starts) / (WIDTHS_A_SECOND * TRAVEL_SECONDS)
        distance = max(wide, CLOSEST_M) * whole.focal / whole.width
        x, y = (float(at) for at in self.course.at(self.moment.starts))
        ground = float(self._height_at(np.array([x]), np.array([y]))[0])
        close = replace(whole, x=x, y=y, z=ground + lift, distance=min(distance, whole.distance))
        return close, whole

    def _leaving(self, close: Pose, whole: Pose, share: float, along: float, lift: float) -> Pose:
        """From over the marker out to the whole route, even to the eye. What is looked at goes
        from the marker to the middle of the route with the distance, so the marker is never
        further from the middle of the frame than it is on the whole route."""
        distance = math.exp(
            math.log(close.distance) * (1 - share) + math.log(whole.distance) * share
        )
        apart = whole.distance - close.distance
        moved = (distance - close.distance) / apart if apart > 1 else share
        over = self._beside(replace(close, distance=distance), along, lift)
        return replace(
            whole,
            x=over.x + (whole.x - over.x) * moved,
            y=over.y + (whole.y - over.y) * moved,
            z=over.z + (whole.z - over.z) * moved,
            distance=distance,
        )

    def _beside(self, close: Pose, along: float, lift: float) -> Pose:
        """Over the marker as it rides, but not in every bend of the way."""
        near = close.distance * close.width / close.focal * _STEADY
        here = np.linspace(along - near, along + near, 41)
        x, y = self.course.at(np.clip(here, self.moment.starts, self.moment.ends))
        z = float(self._height_at(x, y).mean()) + lift
        return replace(close, x=float(x.mean()), y=float(y.mean()), z=z)

    def _whole(self, lift: float) -> Pose:
        """The closest look at the whole route that keeps it inside its part of the frame."""
        width, height = self._size
        left, top, right, bottom = _ROOM_NARROW if height >= width else _ROOM_WIDE
        rng = random.Random(self.moment.seed)
        focal = _FOCAL_HILLS if self._style.hilly else _FOCAL_PLAINS
        lens = focal * min(self._size) / 1080
        x, y = self.course.at(np.linspace(0, self.course.length, _ROUTE_POINTS))
        high = self._height_at(x, y)
        low_x, low_y, high_x, high_y = self.course.box
        pose = Pose(
            (low_x + high_x) / 2, (low_y + high_y) / 2, float(high.mean()) + lift,
            math.hypot(high_x - low_x, high_y - low_y) + self._closest,
            _pitch(self._style.pitch, height * (1 - (top + bottom) / 2) / lens) if self.moment.tilted else 90.0, rng.choice((-1, 1)) * rng.uniform(*_BESIDE_NORTH),
            lens,
            (left + right) / 2 * width, (top + bottom) / 2 * height, width, height,
        )  # fmt: skip
        room = np.array([(right - left) * width, (bottom - top) * height])
        for _ in range(_ROUNDS):
            at, _ = Lens(pose).place(x, y, high)
            off = (at.min(axis=0) + at.max(axis=0)) / 2 - (pose.across, pose.down)
            fills = float((np.ptp(at, axis=0) / room).max())
            # What is off on the frame, on the ground: a tilted frame squeezes it from top to
            # bottom. Half of it a round, for what is near moves more than what is far.
            aside = 0.5 * off * pose.distance / pose.focal
            aside[1] /= math.sin(math.radians(pose.pitch))
            turn = math.radians(pose.heading)
            pose = replace(
                pose,
                x=pose.x + aside[0] * math.cos(turn) - aside[1] * math.sin(turn),
                y=pose.y + aside[0] * math.sin(turn) + aside[1] * math.cos(turn),
                distance=max(pose.distance * fills, self._closest * pose.focal / width),
            )
        return pose

    def _blocked(self, pose: Pose) -> float:
        """How many metres the ground is too high for the camera's way to what it looks at."""
        turn, down = math.radians(pose.heading), math.radians(pose.pitch)
        back = np.linspace(0.45, 1.0, 12) * pose.distance
        x = pose.x - math.sin(turn) * math.cos(down) * back
        y = pose.y + math.cos(turn) * math.cos(down) * back
        sight = pose.z + math.sin(down) * back
        return float((self._height_at(x, y) + _FREE_AIR - sight).max())


def _pitch(wanted: float, below: float) -> float:
    """No steeper than keeps the lowest row of the frame, so many focal lengths `below` what the
    camera looks at, before the camera: under its own feet there is no direction to look in."""
    return min(wanted, _STRAIGHT_DOWN - math.degrees(math.atan(below)))


def _eased(share: Floats) -> Floats:
    share = np.clip(share, 0, 1)
    return share * share * (3 - 2 * share)
