"""One map of a route, frame by frame: where the marker is, and where the camera looks from.

A map stands between two shots of a film. The shot before shrinks to the place it was taken at, the
marker travels to the place of the next one, all of it stands still long enough to be read, and the
next shot opens from its place.

The camera does one of two things, and nothing in between. It stands completely still, with the way
as large as the frame and what is written on it allow. Or it follows: low behind the marker on the
last stretch of the way, along a curve of its own that knows nothing of bends and bumps, and then up
to the whole way. A way that doesn't suit the second gets the first.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from copy import copy
from dataclasses import dataclass, field, replace
from typing import NamedTuple, Self

import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.course import Course
from immich_memories.route_map.pace import (
    ALL_OF_IT_SECONDS,
    CLOSEST_M,
    FLIGHT_SECONDS,
)
from immich_memories.route_map.terrain import Style
from immich_memories.route_map.view import Lens, Pose
from immich_memories.route_map.words import CORNERS, Corner
from immich_memories.titles.map_pins import Box
from immich_memories.tracks.line import Floats

__all__ = ["HeightAt", "Label", "Moment", "Photo", "Ride", "RoomFor", "Wait", "eased"]

# Ordinary video or its signed, high precision equivalent for a picture with highlights.
Photo = NDArray[np.uint8 | np.int16]

# Pixels of a frame 1080 on its short side that the way keeps from the edges, and from the words.
_EDGE, _OFF_WORDS = 96, 44
# Degrees the camera stands beside north, to one side or the other. It turns further, by these
# steps, when the way is then so many times as large.
_BESIDE_NORTH = (4.0, 14.0)
_TURNS, _WORTH_TURNING = (0, -30, 30, -60, 60, -90, 90), 1.3
# A camera that comes from behind the marker may end on the map the other way up.
_TURNS_AFTER = (*_TURNS, -120, 120, -150, 150, 180)
# Corners this close to the best one are as good.
_AS_LARGE = 0.97
# How large the way stays at least where names stand beside it, of what it is without.
_LEAST_WITH_NAMES = 0.85
# How long the lens is, for frames of 1080 pixels on their short side.
_FOCAL_PLAINS, _FOCAL_HILLS = 1650.0, 1500.0
# Metres of free air under the camera, along what it looks at.
_FREE_AIR = 160.0
_ROUTE_POINTS, _ROUNDS = 600, 40
# Where the way finds room beside the words is tried with every so many of them.
_THINNED = 5
# A camera that follows is this many times as close as one that sees the whole way, or as close
# as the ground stays sharp; less than half as far is no other view.
_NEARER, _LEAST_NEARER = 4.0, 2.0
# Frame widths a second the marker rides before it.
_FOLLOWED_WIDTHS = 0.2
# The seconds it takes to rise, and those of them the marker still rides.
_RISES_IN, _RIDES_ON = 3.6, 1.6
# Where the marker is on the frame then, from the top, and the least degrees below the horizon.
_LOW_ON_FRAME, _UNDER_HORIZON = 0.6, 12.0
# And from the side the words are on: in the middle, or further off when the way is under them.
_ACROSS = (0.5, 0.6, 0.7)
# The most degrees it turns while it follows, and while it rises.
_TURNS_WITH, _TURNS_RISING = 60.0, 100.0
# Pixels the marker keeps from the edges on the way up: a way that ends beside one is seen to.
_INSIDE = 64
# And the way from the words, while it moves past them.
_CLEAR = 16

# The seconds the marker takes to stop where it waits, and to be on its way again.
_STOPS_IN = 0.5
# It waits once the shot before the map has left its place, this long after it set off, and rides
# at least this long between two waits.
_FIRST_RIDES, _RIDES_BETWEEN = 0.5, 0.6

HeightAt = Callable[[Floats, Floats], Floats]
# What is written in a corner of the frame, None for nothing.
RoomFor = Callable[[Corner], Box | None]


class Label(NamedTuple):
    """A name beside the way: where its place is on the ground, and the pixels the letters need to
    the left and right of it, and above and below."""

    x: float
    y: float
    left: float
    right: float
    over: float


_Way = tuple[Floats, Floats, Floats]


@dataclass(frozen=True, eq=False)
class Wait:
    """Where along the way the marker stops for something to be looked at, and for how long: a
    picture that was taken there, or what the map `tells` of the way."""

    metre: float
    seconds: float
    picture: Photo | None = field(default=None, repr=False)
    tells: str = ""


@dataclass(frozen=True)
class Moment:
    """What the marker rides of the way, in metres along the course, told in `seconds`."""

    starts: float
    ends: float
    seconds: float
    seed: int = 0
    # Seen at an angle, or from straight above.
    tilted: bool = True
    # Where the shot before the map was taken, None where the marker starts; and where the next
    # one opens from, None where the marker stops.
    comes: float | None = None
    opens: float | None = None
    # The camera goes with the marker and then rises, if the way suits that.
    follows: bool = False
    # The seconds it rides, when there is time for them.
    rides: float = ALL_OF_IT_SECONDS
    # In the order the marker gets there. They come on top of the ride.
    waits: Sequence[Wait] = ()


# Degrees: as steep as any part of a frame seen at an angle looks.
_STRAIGHT_DOWN = 84.0


class _View(NamedTuple):
    pose: Pose
    corner: Corner
    # Metres above the ground on the whole, to see over the hills.
    lift: float = 0.0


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
        room_for: RoomFor = lambda _corner: None,
        labels: Sequence[Label] = (),
    ) -> None:
        """`closest` is the least a frame's width may cover, in metres: nearer, the ground blurs."""
        self.course = course
        self.moment = moment
        self.fps = fps
        # All of it is worked out as if the marker never waited: that comes on top.
        seconds = moment.seconds - sum(wait.seconds for wait in moment.waits)
        # A length on a beat has half a frame more, which rounding would give away.
        self.frames = max(1, math.floor(seconds * fps + 1e-6))
        self._style, self._size, self._height_at = style, size, height_at
        self._closest, self._labels = closest, labels
        # When the next shot starts to open, and when everything has come to rest before that.
        self.arrives = seconds - FLIGHT_SECONDS
        self.rests = min(FLIGHT_SECONDS + moment.rides, self.arrives)
        self._seconds = np.arange(self.frames) / fps
        # The room the words take in each corner is asked for with every view that is tried.
        self._words = {corner: room_for(corner) for corner in CORNERS}
        view = self._with_names(self._views(_TURNS)[0])
        # The corner the words stand in.
        self.corner = view.corner
        self.along = course.paced(
            moment.starts, moment.ends, self._gone(FLIGHT_SECONDS, self.rests)
        )
        self.poses = [view.pose] * self.frames
        self._sets_off = moment.starts
        self.follows = moment.follows and any(map(self._followed, self._views(_TURNS_AFTER)))
        # The waits it passes, each with the second from which it lasts. The time of another goes
        # to the whole way at the end.
        self.waits: list[tuple[Wait, float]] = []
        if moment.waits:
            self._wait([wait for wait in moment.waits if wait.metre >= self._sets_off])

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

    def _wait(self, waits: Sequence[Wait]) -> None:
        """Let everything come softly to a stop where the marker waits, and go on after."""
        waits = sorted(waits, key=lambda wait: wait.metre)
        whole = max(1, math.floor(self.moment.seconds * self.fps + 1e-6))
        seconds = np.arange(whole) / self.fps
        waited, earliest = 0.0, FLIGHT_SECONDS + _FIRST_RIDES
        for wait in waits:
            rode = float(np.searchsorted(self.along, wait.metre)) / self.fps
            # On a frame, so that all of them are one while it waits.
            stop = round(min(max(rode, earliest), self.rests) * self.fps) / self.fps
            seconds = _held(seconds, stop, wait.seconds)
            self.waits.append((wait, stop + waited))
            waited, earliest = waited + wait.seconds, stop + _RIDES_BETWEEN
        numbers = np.clip(seconds * self.fps, 0, self.frames - 1)
        self.along = np.interp(numbers, np.arange(self.frames), self.along)
        self.poses = [_on_the_move(self.poses, float(number)) for number in numbers]
        self.frames, self._seconds = whole, np.arange(whole) / self.fps
        self.arrives = self.moment.seconds - FLIGHT_SECONDS
        self.rests += waited

    def _gone(self, since: float, until: float) -> Floats:
        """The share of something that is over on every frame, from one second to another."""
        return eased((self._seconds - since) / max(until - since, 0.1))

    # --- The camera that stands still ---

    def _views(self, turns: Sequence[int]) -> list[_View]:
        """The whole way from every side and with the words in every corner, the best first: as
        large as it can be, north up if that costs little."""
        rng = random.Random(self.moment.seed)
        beside = rng.choice((-1, 1)) * rng.uniform(*_BESIDE_NORTH)
        views: list[_View] = []
        for turn in turns:
            here = [_View(self._fitted(beside + turn, corner), corner) for corner in CORNERS]
            # Break a near tie in favour of the corner that leaves room for names.
            best = min(view.pose.distance for view in here) / _AS_LARGE
            views += sorted(here, key=lambda v: (max(v.pose.distance, best), self._crowded(v.pose)))
        nearest = min(view.pose.distance for view in views)
        large = [view for view in views if view.pose.distance <= _WORTH_TURNING * nearest]
        return [self._over_the_hills(view) for view in large]

    def _crowded(self, pose: Pose) -> float:
        """How far the names would stick into the frame's margins."""
        if not self._labels:
            return 0.0
        edge = _EDGE * min(self._size) / 1080
        boxes = np.vstack([self._around(pose, label) for label in self._labels])
        nearest = np.minimum(boxes, self._size - boxes)
        return float(np.maximum(0.0, edge - nearest).sum())

    def _over_the_hills(self, view: _View) -> _View:
        """Higher up when the ground stands in the way."""
        blocked = self._blocked(view.pose)
        if blocked <= 0:
            return view
        pose = self._fitted(view.pose.heading, view.corner, lift=blocked)
        return view._replace(pose=pose, lift=blocked)

    def _fitted(self, heading: float, corner: Corner, lift: float = 0.0) -> Pose:
        """The closest look at the way that keeps it off the edges and off the words."""
        return self._off_the_words(heading, corner, lift, self._all_of_it(), ())

    def _all_of_it(self) -> _Way:
        x, y = self.course.at(np.linspace(0.0, self.course.length, _ROUTE_POINTS))
        return x, y, self._height_at(x, y)

    def _with_names(self, view: _View) -> _View:
        """The way fills the frame: a name beside it, the first ones first, only gets the room
        that is left."""
        way, pose = self._all_of_it(), view.pose
        furthest = pose.distance / _LEAST_WITH_NAMES
        named: tuple[Label, ...] = ()
        for label in self._labels:
            if self._shows(pose, label):
                sides = [(*named, side) for side in self._sides(pose, way, label)]
                fitted = [
                    self._off_the_words(pose.heading, view.corner, view.lift, way, side)
                    for side in sides
                ]
                best = min(range(len(sides)), key=lambda which: fitted[which].distance)
                if fitted[best].distance <= furthest:
                    pose, named = fitted[best], sides[best]
        return view._replace(pose=pose)

    def _off_the_words(
        self, heading: float, corner: Corner, lift: float, way: _Way, labels: Sequence[Label]
    ) -> Pose:
        (wide, high), edge = self._size, _EDGE * min(self._size) / 1080
        inside = Box(edge, edge, wide - edge, high - edge)
        pose = self._filling(inside, heading, way, lift, labels)
        words = self._words[corner]
        if words is None:
            return pose
        off = _OFF_WORDS * min(self._size) / 1080
        words = Box(words.left - off, words.top - off, words.right + off, words.bottom + off)
        at = self._seen(pose, way, labels)
        room = _beside(at, words, inside)
        for _ in range(_ROUNDS):
            pose = self._filling(room, heading, way, lift, labels)
            at = self._seen(pose, way, labels)
            if not _within(at, words).any():
                break
            # Seen at an angle a way changes its shape a little where it goes: a bit smaller.
            across, down = 0.02 * (room.right - room.left), 0.02 * (room.bottom - room.top)
            room = Box(room.left + across, room.top + down, room.right - across, room.bottom - down)
        return pose

    def _seen(self, pose: Pose, way: _Way, labels: Sequence[Label]) -> Floats:
        """Where the way is on the frame, and the corners of what its names may take."""
        at, _ = Lens(pose).place(*way)
        return np.vstack((at, *(self._around(pose, label) for label in labels)))

    def _around(self, pose: Pose, label: Label) -> Floats:
        x, y = np.array([label.x]), np.array([label.y])
        at, _ = Lens(pose).place(x, y, self._height_at(x, y))
        aside, over = (-label.left, label.right), (-label.over, label.over)
        return at + np.array([(across, down) for across in aside for down in over])

    def _shows(self, pose: Pose, label: Label) -> bool:
        at = self._around(pose, label).mean(axis=0)
        return bool(np.all(at > 0) and np.all(at < self._size))

    def _sides(self, pose: Pose, way: _Way, label: Label) -> list[Label]:
        """A name stands above or below its place, or on one side of it, where the way leaves it
        room: all of these when it does nowhere."""
        at, _ = Lens(pose).place(*way)
        x, y = self._around(pose, label).mean(axis=0).tolist()
        wide, over = label.left + label.right + _OFF_WORDS * min(self._size) / 1080, label.over

        def free(left: float, top: float, right: float, bottom: float) -> bool:
            return not _within(at, Box(x + left, y + top, x + right, y + bottom)).any()

        sides = []
        if any(free(-label.left, up, label.right, up + over) for up in (-over, 0.0)):
            sides.append(label)
        if free(-wide, -over / 2, 0.0, over / 2):
            sides.append(label._replace(left=wide, right=0.0))
        if free(0.0, -over / 2, wide, over / 2):
            sides.append(label._replace(left=0.0, right=wide))
        return sides or [label]

    def _filling(
        self, room: Box, heading: float, way: _Way, lift: float, labels: Sequence[Label]
    ) -> Pose:
        """The way in the middle of a part of the frame, as large as that."""
        width, height = self._size
        x, y, high = way
        focal = _FOCAL_HILLS if self._style.hilly else _FOCAL_PLAINS
        lens = focal * min(self._size) / 1080
        across, down = (room.left + room.right) / 2, (room.top + room.bottom) / 2
        pose = Pose(
            float(x.min() + x.max()) / 2, float(y.min() + y.max()) / 2, float(high.mean()) + lift,
            math.hypot(float(np.ptp(x)), float(np.ptp(y))) + self._closest,
            _pitch(self._style.pitch, (height - down) / lens) if self.moment.tilted else 90.0,
            heading, lens, across, down, width, height,
        )  # fmt: skip
        space = np.array([room.right - room.left, room.bottom - room.top])
        for _ in range(_ROUNDS):
            at = self._seen(pose, way, labels)
            off = (at.min(axis=0) + at.max(axis=0)) / 2 - (pose.across, pose.down)
            fills = float((np.ptp(at, axis=0) / space).max())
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

    # --- The camera that follows and rises ---

    def _followed(self, view: _View) -> bool:
        """Take the way with the marker and up to this view, when it can be a calm one."""
        whole = view.pose
        covers = whole.distance * whole.width / whole.focal
        nearer = min(_NEARER, covers / self._closest)
        if nearer < _LEAST_NEARER:
            return False
        rises = self.rests - _RISES_IN
        rides = rises + _RIDES_ON - FLIGHT_SECONDS
        stretch = _FOLLOWED_WIDTHS * covers / nearer * rides
        starts = max(self.moment.starts, self.moment.ends - stretch)
        if any(w.picture is not None and w.metre < starts for w in self.moment.waits):
            # It would never pass the place of a picture.
            return False
        gone = self._gone(FLIGHT_SECONDS, rises + _RIDES_ON)
        along = self.course.paced(starts, self.moment.ends, gone)
        x, y = self.course.at(along)
        heading = _looks(x, y, gone, whole.heading)
        if heading is None:
            return False
        view = self._with_names(view)
        whole = view.pose
        up = self._gone(rises, self.rests)
        for across in _ACROSS:
            across = 1 - across if view.corner[0] else across
            behind = self._behind(whole, nearer, (x, y), gone, heading, across)
            both = zip(behind, up, strict=True)
            poses = [_between(low, whole, float(share)) for low, share in both]
            if self._can_be_followed(poses, along, view.corner):
                self.along, self.poses, self.corner = along, poses, view.corner
                self._sets_off = starts
                return True
        return False

    def _behind(
        self,
        whole: Pose,
        nearer: float,
        marker: tuple[Floats, Floats],
        gone: Floats,
        looks: Floats,
        across: float,
    ) -> list[Pose]:
        """Low behind the marker, on the one smooth curve nearest to its way: a camera that took
        every bend and every bump of the ground would shake."""
        x, y = (_curve(gone, at) for at in marker)
        down = _LOW_ON_FRAME * whole.height
        pitch = _UNDER_HORIZON + math.degrees(math.atan(down / whole.focal))
        low = replace(
            whole,
            z=float(self._height_at(*marker).mean()),
            distance=whole.distance / nearer,
            pitch=min(pitch, whole.pitch) if self.moment.tilted else 90.0,
            across=across * whole.width,
            down=down,
        )
        poses = [
            replace(low, x=float(a), y=float(b), heading=float(turn))
            for a, b, turn in zip(x, y, looks, strict=True)
        ]
        lift = max(0.0, *(self._blocked(pose) for pose in poses[:: max(1, self.frames // 40)]))
        return [replace(pose, z=pose.z + lift) for pose in poses]

    def _can_be_followed(self, poses: list[Pose], along: Floats, corner: Corner) -> bool:
        """Whether the marker stays well inside the frame, the way off the words, and the camera
        above the ground, on all of it."""
        words = self._words[corner]
        if words is not None:
            off = _CLEAR * min(self._size) / 1080
            words = Box(words.left - off, words.top - off, words.right + off, words.bottom + off)
        for number in range(0, self.frames, 6):
            pose, here = poses[number], float(along[number])
            x, y = self.course.at(np.linspace(0.0, here, _ROUTE_POINTS))
            at, away = Lens(pose).place(x, y, self._height_at(x, y))
            edge = np.minimum(at[-1], self._size - at[-1]).min()
            if away[-1] <= 0 or edge < _INSIDE * min(self._size) / 1080:
                return False
            written = number >= FLIGHT_SECONDS * self.fps
            if (
                words is not None
                and written
                and _within(at[away > 0.1 * pose.distance], words).any()
            ):
                return False
            if self._blocked(pose) > _FREE_AIR / 2:
                return False
        return True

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


def eased(share: Floats) -> Floats:
    """A move that starts and ends softly."""
    share = np.clip(share, 0, 1)
    return share * share * (3 - 2 * share)


def _within(at: Floats, box: Box) -> np.ndarray:
    return np.all((at > (box.left, box.top)) & (at < (box.right, box.bottom)), axis=1)


def _beside(at: Floats, words: Box, inside: Box) -> Box:
    """The largest place for a way of this shape beside the words, as near to the middle of the
    frame as it can be."""
    low, high = at.min(axis=0), at.max(axis=0)
    # A bend between two samples can sit on the words. Catch it before committing
    # to this corner: shrinking from there can lose most of the route's size.
    sampled = at[::_THINNED]
    first, last = np.array(inside[:2]), np.array(inside[2:])
    steps = np.stack(np.meshgrid(*(np.linspace(0, 1, 21),) * 2), axis=-1).reshape(-1, 1, 2)
    towards = np.argsort(np.abs(steps - 0.5).sum(axis=(1, 2)), kind="stable")
    steps = steps[towards]
    for share in np.arange(1.0, 0.24, -0.02):
        shape, large = (sampled - low) * share, (high - low) * share
        corners = first + steps * (last - first - large)
        placed = shape[None] + corners
        crossed = np.all((placed > words[:2]) & (placed < words[2:]), axis=2).any(axis=1)
        for corner in corners[~crossed]:
            if _within((at - low) * share + corner, words).any():
                continue
            left, top = corner[0].tolist()
            return Box(left, top, left + float(large[0]), top + float(large[1]))
    return inside


def _curve(gone: Floats, values: Floats) -> Floats:
    """The curve nearest to these values that turns back twice at most."""
    return np.asarray(np.polyval(np.polyfit(gone, values, 3), gone))


def _looks(x: Floats, y: Floats, gone: Floats, ends: float) -> Floats | None:
    """The degrees from north a camera behind the marker looks: where the way goes on the whole,
    turning evenly, one way only, and on the same way round when it rises to `ends`. None where
    that would be dizzying."""
    at = [np.interp(share, gone, values) for share in (0.0, 0.5, 1.0) for values in (x, y)]
    first, second, whole = (
        math.degrees(math.atan2(two[0] - one[0], one[1] - two[1]))
        for one, two in ((at[:2], at[2:4]), (at[2:4], at[4:]), (at[:2], at[4:]))
    )
    # Measured from how the whole way is seen.
    first, second, whole = (_turned(each - ends) for each in (first, second, whole))
    bend = _turned(second - first)
    one_way = bend * -(first + bend) > 0 and abs(bend) <= _TURNS_WITH
    looks = (first, first + bend) if one_way else (whole, whole)
    if abs(looks[1]) > _TURNS_RISING:
        return None
    return ends + looks[0] + (looks[1] - looks[0]) * gone


def _turned(degrees: float) -> float:
    """The same direction the short way round."""
    return (degrees + 180) % 360 - 180


def _held(seconds: Floats, stop: float, waits: float) -> Floats:
    """The second of a ride that goes on, for each of one that waits so long at `stop`."""
    slows, sets_off = stop - _STOPS_IN / 2, stop + waits - _STOPS_IN / 2
    # An even brake covers half the way of the same time without it, and so does an even start.
    into = np.clip(seconds - slows, 0, _STOPS_IN)
    after = np.clip(seconds - sets_off, 0, _STOPS_IN)
    braked = into - into**2 / (2 * _STOPS_IN)
    started = after**2 / (2 * _STOPS_IN)
    rode_on = np.maximum(seconds - sets_off - _STOPS_IN, 0)
    return np.asarray(np.minimum(seconds, slows) + braked + started + rode_on)


def _on_the_move(poses: Sequence[Pose], number: float) -> Pose:
    """The pose between two frames that follow each other."""
    first = int(number + 1e-6)
    part = max(0.0, number - first)
    one, two = poses[first], poses[min(first + 1, len(poses) - 1)]
    if part < 1e-6 or one == two:
        return one

    def on(name: str) -> float:
        since: float = getattr(one, name)
        return since + (getattr(two, name) - since) * part

    return replace(
        one,
        x=on("x"), y=on("y"), z=on("z"), distance=on("distance"),
        pitch=on("pitch"), heading=on("heading"), across=on("across"), down=on("down"),
    )  # fmt: skip


def _between(low: Pose, high: Pose, share: float) -> Pose:
    """Part of the way up from one view to another, even to the eye. What is looked at goes along
    with the distance, so the marker is never further from the middle than at either end."""
    distance = math.exp(math.log(low.distance) * (1 - share) + math.log(high.distance) * share)
    moved = (distance - low.distance) / (high.distance - low.distance)

    def on(one: float, two: float, by: float) -> float:
        return one + (two - one) * by

    return replace(
        high,
        x=on(low.x, high.x, moved), y=on(low.y, high.y, moved), z=on(low.z, high.z, moved),
        distance=distance,
        pitch=on(low.pitch, high.pitch, share), heading=on(low.heading, high.heading, share),
        across=on(low.across, high.across, share), down=on(low.down, high.down, share),
    )  # fmt: skip
