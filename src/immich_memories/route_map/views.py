"""The camera of a route map at every frame: down to the marker, along with it, and back up."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np

from immich_memories.route_map.camera import Behind, Camera, from_above, tilted
from immich_memories.route_map.course import Box, Course, box_around
from immich_memories.route_map.layout import Layout
from immich_memories.route_map.motion import between, flown, mix
from immich_memories.route_map.scene import Look, Scene
from immich_memories.tracks.line import Floats

# How much nearer the camera is when it follows the marker, and never nearer than this.
_NEARER = 2.6
_NEAREST_M_PER_PX = 2.2
# Degrees a second a tilted camera turns on average: half a turn in one second makes dizzy.
_TURN_A_SECOND = 45.0
# Down onto the ground while it follows, and for the whole route at the end.
_PITCH = (33.0, 60.0)


def middle(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


@dataclass(frozen=True, eq=False)
class Journey:
    """The marker and the camera, frame by frame."""

    travelled: Floats
    x: Floats = field(repr=False)
    y: Floats = field(repr=False)
    heights: Floats
    headings: Floats
    scene: Scene
    layout: Layout

    @classmethod
    def of(cls, scene: Scene, layout: Layout, fps: float) -> Journey:
        times = np.arange(max(1, round(scene.moments.seconds * fps))) / fps
        # To the millimetre: frames that show the same are then drawn from the same numbers.
        course = scene.course
        ridden = scene.ride.clock(times)
        travelled = np.interp(ridden, course.clock, course.along).round(3)
        x, y = scene.course.at(travelled)
        ways = scene.moments.ways()
        return cls(
            travelled,
            flown(x, times, ways).round(3),
            flown(y, times, ways).round(3),
            np.array([scene.moments.height(float(time)) for time in times]),
            _headings(scene, times),
            scene,
            layout,
        )

    def __len__(self) -> int:
        return len(self.travelled)

    def _last(self, frame: int) -> bool:
        return frame > len(self) / 2

    def wide_box(self, frame: int) -> Box:
        """What the widest view shows: the journey where it opens or closes on it, else the day."""
        scene = self.scene
        if scene.others and (scene.whole or not self._last(frame)):
            return box_around([scene.course, *(other.course for other in scene.others)])
        return scene.course.box

    def camera(self, frame: int) -> Camera:
        if self.scene.look is Look.FOLLOW:
            return self._from_behind(frame)
        return self._from_above(frame)

    def _from_above(self, frame: int) -> Camera:
        view, box = self.layout, self.wide_box(frame)
        wide = _scale(box, view.route, self.layout.unit)
        day = _scale(self.scene.course.box, view.route, self.layout.unit)
        near = min(day, max(day / _NEARER, _NEAREST_M_PER_PX / view.unit))
        scale = math.exp(mix(math.log(near), math.log(wide), self.heights[frame]))
        # In step with the scale, places leave the marker in straight lines on the screen.
        share = (scale - near) / (wide - near) if wide > near else self.heights[frame]
        ground, screen = middle(box), middle(view.route)
        return from_above(
            mix(self.x[frame], ground[0], share),
            mix(self.y[frame], ground[1], share),
            scale,
            (mix(view.marker[0], screen[0], share), mix(view.marker[1], screen[1], share)),
            view.height,
        )

    def _from_behind(self, frame: int) -> Camera:
        view, height = self.layout, float(self.heights[frame])
        # The turn at the wide end is the one the marker has there: only the camera rises.
        wide = self._closing if self._last(frame) else self._opening
        near = min(wide.distance / 1.4, max(wide.distance / 3.2, 1100.0))
        distance = math.exp(mix(math.log(near), math.log(wide.distance), height))
        share = (distance - near) / (wide.distance - near)
        screen = middle(view.route)
        look = Behind(
            mix(self.x[frame], wide.x, share),
            mix(self.y[frame], wide.y, share),
            distance,
            mix(*_PITCH, height),
            mix(float(self.headings[frame]), wide.heading, height),
        )
        spot = (mix(view.marker[0], screen[0], share), mix(view.marker[1], screen[1], share))
        return tilted(look, self._focal, spot, view.height)

    @property
    def _focal(self) -> float:
        return 1.12 * min(self.layout.width, self.layout.height)

    @cached_property
    def _opening(self) -> Behind:
        return self._wide_from_behind(0)

    @cached_property
    def _closing(self) -> Behind:
        return self._wide_from_behind(len(self) - 1)

    def _wide_from_behind(self, frame: int) -> Behind:
        """The tilted view that shows everything `wide_box` holds, found by trying."""
        box, room = self.wide_box(frame), self.layout.route
        heading, focal = float(self.headings[frame]), self._focal
        x, y = np.array([(x, y) for x in (box[0], box[2]) for y in (box[1], box[3])]).T
        if box == self.scene.course.box:
            x, y = self.scene.course.x[::8], self.scene.course.y[::8]
        look = Behind(
            *middle(box), 3 * max(box[2] - box[0], box[3] - box[1], 1500.0), _PITCH[1], heading
        )
        turn, down = math.radians(heading), math.sin(math.radians(_PITCH[1]))
        for _ in range(24):
            seen, _ahead = tilted(look, focal, middle(room), self.layout.height).project(x, y)
            low, high = seen.min(axis=0), seen.max(axis=0)
            wrong = (low + high) / 2 - middle(room)
            metres = look.distance / focal
            right, back = wrong[0] * metres, wrong[1] * metres / down
            fill = max(
                (high[0] - low[0]) / (room[2] - room[0]), (high[1] - low[1]) / (room[3] - room[1])
            )
            look = replace(
                look,
                x=look.x + 0.8 * (right * math.cos(turn) - back * math.sin(turn)),
                y=look.y + 0.8 * (right * math.sin(turn) + back * math.cos(turn)),
                distance=max(1500.0, look.distance * max(fill, 0.05) ** 0.7),
            )
        return look


def _scale(box: Box, room: Box, unit: float) -> float:
    """Metres a pixel so that the box fits; a short loop isn't blown up beyond recognition."""
    fits = max((box[2] - box[0]) / (room[2] - room[0]), (box[3] - box[1]) / (room[3] - room[1]))
    return max(fits, _NEAREST_M_PER_PX / unit)


def _headings(scene: Scene, times: Floats) -> Floats:
    """One heading for every picture, turned to on the way there, never faster than is calm."""
    ahead = _way_at(scene.course, np.array([stop.metres for stop in scene.stops]))
    enters, goes = scene.moments.enters, scene.moments.goes
    heading = float(ahead[0])
    headings = np.full(len(times), heading)
    for wanted, start, end in zip(ahead[1:], goes, enters[1:], strict=False):
        most = _TURN_A_SECOND * (end - start)
        turn = min(most, max(-most, (float(wanted) - heading + 180) % 360 - 180))
        headings += turn * np.array([between(float(time), start, end) for time in times])
        heading += turn
    return headings


def _way_at(course: Course, metres: Floats) -> Floats:
    """Which way the route goes around some places, in degrees clockwise from north."""
    reach = max(500.0, course.length * 0.06)
    after = course.at(np.minimum(metres + reach, course.length))
    before = course.at(np.maximum(metres - reach, 0))
    return np.degrees(np.arctan2(after[0] - before[0], before[1] - after[1]))
