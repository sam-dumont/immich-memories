"""One frame of a route map at a time."""

from __future__ import annotations

import math
from collections.abc import Sequence

import cv2
import numpy as np

from immich_memories.route_map import ink
from immich_memories.route_map.camera import Camera
from immich_memories.route_map.course import Course
from immich_memories.route_map.ground import Ground
from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.layout import Layout, thumbs_beside
from immich_memories.route_map.motion import (
    GROW_S,
    GROWN,
    SHRINK_S,
    between,
    ease,
    mix,
    settle,
)
from immich_memories.route_map.scene import Scene
from immich_memories.route_map.views import Journey
from immich_memories.titles.colors import ceil_rgb_for_hdr
from immich_memories.tracks.line import Floats

_WHITE = (255, 255, 255)
_INK = (62, 52, 44)
_PANEL = np.array([246, 241, 230], np.float32)
_LINE_PX = 8.0
# A picture leans a little, each its own way, so a row of them doesn't look stamped.
_LEAN = (-1.6, 1.3, -1.0, 1.7)
_JOIN_FADE_S = 0.25


class Painter:
    """Draws any frame of a scene, in any order: nothing is carried from one to the next."""

    def __init__(
        self, scene: Scene, ground: Ground, width: int, height: int, fps: float, *, hdr: bool
    ) -> None:
        self.scene, self.ground, self.fps = scene, ground, fps
        self.layout = Layout.of(width, height, scene.look)
        self.journey = Journey.of(scene, self.layout, fps)
        self._white = ceil_rgb_for_hdr(_WHITE) if hdr else _WHITE
        self._words = _INK if ground.pale or self.layout.chart else self._white
        unit = self.layout.unit
        self._cards = [
            ink.Card(stop.picture, self.layout.card_box, unit, self._white) for stop in scene.stops
        ]
        small = 4 * self.layout.thumb
        self._minis = [
            # Its edge is as thick on screen as a line of the map, so it still reads as a card.
            ink.Card(stop.picture, (small, small), 2.6 * unit, self._white)
            for stop in scene.stops
        ]
        self._thumbs = [
            self.layout.thumb * math.sqrt(card.width / card.height) for card in self._cards
        ]
        self._sides = self._beside_the_route()
        self._said = self._around_the_words()
        joins = scene.course.joins
        crossed = [int(np.searchsorted(self.journey.travelled, join)) for join in joins]
        self._jumps = np.array(crossed, float) / fps

    def __len__(self) -> int:
        return len(self.journey)

    def repeats(self, index: int) -> bool:
        """Whether this frame is the one before it: most are, while a picture stands still."""
        return index > 0 and self._moving_parts(index) == self._moving_parts(index - 1)

    def _moving_parts(self, index: int) -> tuple:
        """Everything a frame is drawn from that changes with the time."""
        time, moments = index / self.fps, self.scene.moments
        return (
            self.journey.camera(index).matrix.tobytes(),
            float(self.journey.travelled[index]),
            tuple(between(time, goes, goes + SHRINK_S) for goes in moments.goes),
            tuple(self._arrived(number, time) for number in range(len(moments.enters))),
            self._there(index),
            self._closing(index) if self.scene.whole or self.scene.words.closing else 0.0,
        )

    def frame(self, index: int) -> Pixels:
        time, camera = index / self.fps, self.journey.camera(index)
        frame = self.ground.seen(camera, self.layout.width)
        self._routes(frame, camera, index)
        if self.layout.chart:
            self._stops_on_the_map(frame, camera, index)
            self._chart(frame, index)
        self._shade(frame, time)
        gone = [between(time, goes, goes + SHRINK_S) for goes in self.scene.moments.goes]
        places = self._places(camera)
        cards = [
            self._box(number, places[number], time, share)
            for number, share in enumerate(gone)
            if share < 1 and time >= self._grows(number)
        ]
        # Stems first: none of them crosses a picture.
        for number, share in enumerate(gone):
            if share < 1 and time >= self._grows(number):
                self._stem_to(frame, number, places[number], time, share)
        for number, share in enumerate(gone):
            if share >= 1:
                self._thumb(frame, number, places[number], [*cards, self._said])
        self._marker(frame, camera, index)
        for number, share in enumerate(gone):
            if share < 1 and time >= self._grows(number):
                self._card(frame, number, places[number], time, share)
        self._write(frame, time)
        return frame

    # --- The route ---

    def _routes(self, frame: Pixels, camera: Camera, index: int) -> None:
        unit, scene = self.layout.unit, self.scene
        done = float(self.journey.travelled[index])
        thick = _LINE_PX * unit
        for other in scene.others:
            lines = self._on_screen(camera, other.course, 0, other.course.length)
            if other.past or (scene.whole and index > len(self) / 2):
                shown = self._closing(index) if scene.whole else 0.0
                ink.faint(frame, lines, 0.75 * thick, other.colour, mix(0.6, 1.0, shown))
            else:
                ink.faint(frame, lines, 0.45 * thick, self._ahead, 0.45)
        ahead = self._on_screen(camera, scene.course, done, scene.course.length)
        ink.faint(frame, ahead, 0.6 * thick, self._ahead, 0.6)
        behind = self._on_screen(camera, scene.course, 0, done)
        ink.ribbon(frame, behind, thick, scene.colour, self._white)

    @property
    def _ahead(self) -> ink.Colour:
        return (128, 106, 84) if self.ground.pale else self._white

    def _on_screen(self, camera: Camera, course: Course, start: float, end: float) -> list[Floats]:
        lines = []
        for line in course.between(start, end):
            seen, ahead = camera.project(line[:, 0], line[:, 1])
            # A tilted camera leaves part of the line behind it: that part has no place.
            hidden = ahead <= camera.nearest
            for part in np.split(np.arange(len(line)), np.flatnonzero(np.diff(hidden)) + 1):
                if len(part) > 1 and not hidden[part[0]]:
                    lines.append(_thinned(seen[part]))
        return lines

    def _marker(self, frame: Pixels, camera: Camera, index: int) -> None:
        x, y = self.scene.course.at(float(self.journey.travelled[index]))
        seen, _ = camera.project(x, y)
        share = self._there(index)
        radius = 15 * self.layout.unit
        if seen[0, 1] < self.layout.floor:
            ink.disc(frame, seen[0], radius, self.scene.colour, self._white, share)

    def _there(self, index: int) -> float:
        """Between two pieces the marker leaves one place and turns up in another."""
        away = float(np.abs(self._jumps - index / self.fps).min(initial=1.0))
        return min(1.0, away / _JOIN_FADE_S)

    # --- The pictures ---

    def _grows(self, number: int) -> float:
        return self.scene.moments.enters[number] - GROWN * GROW_S

    def _arrived(self, number: int, time: float) -> float:
        return min(1.0, max(0.0, (time - self._grows(number)) / GROW_S))

    def _places(self, camera: Camera) -> list[Floats]:
        """Where on the screen each picture was taken: on the map, or on the climbs."""
        stops = np.array([stop.metres for stop in self.scene.stops])
        if self.layout.chart:
            return list(self._on_chart(stops))
        return list(camera.project(*self.scene.course.at(stops))[0])

    def _beside_the_route(self) -> list[tuple[float, float]]:
        """How far from its place each small picture sits: settled once, on the closing view."""
        sizes = [
            (
                width + 24 * self.layout.unit,
                width * card.height / card.width + 24 * self.layout.unit,
            )
            for width, card in zip(self._thumbs, self._cards, strict=True)
        ]
        camera = self.journey.camera(len(self) - 1)
        places = np.array(self._places(camera))
        if self.layout.chart:
            return self._over_the_chart(places, sizes)
        route = np.concatenate(
            self._on_screen(camera, self.scene.course, 0, self.scene.course.length)
        )
        unit, view = self.layout.unit, self.layout
        free = (24 * unit, 60 * unit, view.width - 24 * unit, view.words[1] - 40 * unit)
        spots = thumbs_beside(route, places, sizes, free)
        return [
            (spot[0] - place[0], spot[1] - place[1])
            for spot, place in zip(spots, places, strict=True)
        ]

    def _over_the_chart(
        self, places: Floats, sizes: list[tuple[float, float]]
    ) -> list[tuple[float, float]]:
        """Side by side above the climbs, each as near to its own place as the others let it."""
        assert self.layout.chart is not None  # noqa: S101
        left, top, right, _ = self.layout.chart
        across = []
        edge = left
        for place, (width, _height) in zip(places, sizes, strict=True):
            across.append(max(edge + width / 2, place[0]))
            edge = across[-1] + width / 2
        edge = right
        for number in range(len(across) - 1, -1, -1):
            across[number] = min(across[number], edge - sizes[number][0] / 2)
            edge = across[number] - sizes[number][0] / 2
        level = top - 14 * self.layout.unit
        return [
            (x - place[0], level - size[1] / 2 - place[1])
            for x, place, size in zip(across, places, sizes, strict=True)
        ]

    def _thumb(self, frame: Pixels, number: int, place: Floats, cards: Sequence[ink.Box]) -> None:
        aside = self._sides[number]
        spot = (place[0] + aside[0], place[1] + aside[1])
        width, card = self._thumbs[number], self._cards[number]
        own = ink.box_around(spot, width, width * card.height / card.width)
        # A corner that sticks out from under a large picture or the words reads as a mistake.
        share = max(0.0, 1 - 12 * max((ink.covered(own, box) for box in cards), default=0.0))
        ink.faint(frame, [np.array([place, spot])], 3 * self.layout.unit, self._stem, 0.9 * share)
        ink.disc(frame, place, 7 * self.layout.unit, self.scene.colour, self._white)
        if share > 0:
            self._minis[number].draw(frame, spot, width, share=share)

    @property
    def _stem(self) -> ink.Colour:
        return _INK if self.ground.pale or self.layout.chart else self._white

    def _stem_to(self, frame: Pixels, number: int, place: Floats, time: float, gone: float) -> None:
        """The thin line from where a picture was taken to where it is shown large."""
        arrived = self._arrived(number, time)
        spot, _ = self._where(number, place, arrived, gone)
        line = [np.array([place, spot], float)]
        ink.faint(frame, line, 3 * self.layout.unit, self._stem, 0.8 * ease(arrived))

    def _card(self, frame: Pixels, number: int, place: Floats, time: float, gone: float) -> None:
        arrived = self._arrived(number, time)
        near = ease(arrived)
        spot, width = self._where(number, place, arrived, gone)
        lean = _LEAN[number % len(_LEAN)] * near * (1 - gone)
        self._cards[number].draw(frame, spot, width, turn=lean, share=min(1.0, 3 * arrived))
        # The small card's thicker edge takes over on the way, so nothing jumps at the end.
        self._minis[number].draw(frame, spot, width, turn=lean, share=gone)

    def _where(
        self, number: int, place: Floats, arrived: float, gone: float
    ) -> tuple[tuple[float, float], float]:
        """The middle and the width of a large picture: growing out of its place, and back."""
        near, aside, small = ease(arrived), self._sides[number], self._thumbs[number]
        across, down = (
            mix(mix(place[axis], self.layout.card[axis], near), place[axis] + aside[axis], gone)
            for axis in (0, 1)
        )
        width = mix(small * 0.3, self._cards[number].width, settle(arrived))
        return (across, down), math.exp(mix(math.log(width), math.log(small), gone))

    def _box(self, number: int, place: Floats, time: float, gone: float) -> ink.Box:
        spot, width = self._where(number, place, self._arrived(number, time), gone)
        card = self._cards[number]
        return ink.box_around(spot, width, width * card.height / card.width)

    # --- The climbs ---

    def _stops_on_the_map(self, frame: Pixels, camera: Camera, index: int) -> None:
        """The small pictures stand on the climbs; the map keeps a dot for each."""
        done = float(self.journey.travelled[index])
        for stop in self.scene.stops:
            if stop.metres < done:
                seen, _ = camera.project(*self.scene.course.at(stop.metres))
                ink.disc(frame, seen[0], 9 * self.layout.unit, self.scene.colour, self._white)

    def _on_chart(self, metres: Floats) -> Floats:
        assert self.layout.chart is not None  # noqa: S101
        left, top, right, bottom = self.layout.chart
        course = self.scene.course
        heights = course.altitude_at(course.along)
        low, high = float(heights.min()), float(heights.max())
        # A flat day stays flat: at least 80 metres from the bottom to the top.
        room = max(high - low, 80.0)
        up = (course.altitude_at(metres) - low) / room
        return np.stack(
            [left + metres / course.length * (right - left), bottom - up * (bottom - top)], axis=1
        )

    def _chart(self, frame: Pixels, index: int) -> None:
        layout, course = self.layout, self.scene.course
        assert layout.chart is not None  # noqa: S101
        # The map runs out softly into the paper the climbs are drawn on.
        fade = round(70 * layout.unit)
        first = layout.floor - fade
        share = np.clip((np.arange(first, layout.height) - first) / fade, 0, 1)
        share = (share * share * (3 - 2 * share))[:, None, None].astype(np.float32)
        part = frame[first:]
        part[:] = (part * (1 - share) + _PANEL * share + 0.5).astype(np.uint8)
        done = float(self.journey.travelled[index])
        every = np.linspace(0, course.length, 400)
        whole = self._on_chart(every)
        ink.faint(frame, [whole], 3 * layout.unit, (150, 138, 122), 0.8)
        walked = self._on_chart(np.append(every[every < done], done))
        self._fill(frame, walked, layout.chart[3] + 6 * layout.unit)
        ink.ribbon(frame, [walked], 5 * layout.unit, self.scene.colour, None)
        ink.disc(frame, walked[-1], 11 * layout.unit, self.scene.colour, self._white)

    def _fill(self, frame: Pixels, walked: Floats, floor: float) -> None:
        if len(walked) < 2:
            return
        corners = np.array([[walked[-1, 0], floor], [walked[0, 0], floor]])
        outline = np.concatenate([walked, corners])
        x0, y0 = np.floor(outline.min(axis=0)).astype(int)
        x1, y1 = np.ceil(outline.max(axis=0)).astype(int) + 1
        mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
        points = np.round((outline - (x0, y0) - 0.5) * 16).astype(np.int32)
        cv2.fillPoly(mask, [points], 255, cv2.LINE_AA, 4)
        ink.lay(frame, mask, self.scene.colour, (int(x0), int(y0)), 0.35)

    # --- The words ---

    def _closing(self, index: int) -> float:
        moments = self.scene.moments
        return between(index / self.fps, moments.goes[-1] + 0.4, moments.rests)

    def _blocks(self, time: float) -> list[tuple[str, str, float]]:
        """What is said now, and how clearly: the day, then the whole journey if this ends it."""
        words = self.scene.words
        if not words.closing:
            return [(words.title, words.numbers, 1.0)]
        closed = self._closing(round(time * self.fps))
        said = [
            (words.title, words.numbers, 1 - 2 * closed),
            (*words.closing, 2 * closed - 1),
        ]
        return [block for block in said if block[2] > 0]

    def _shade(self, frame: Pixels, time: float) -> None:
        """Darker ground behind white words, under the pictures so that none of them dims."""
        if self._words == _INK:
            return
        x, y = self.layout.words
        for title, numbers, share in self._blocks(time):
            size, small, wide = self._sized(title, numbers)
            ink.dim(frame, (x, y, x + wide, y + 1.4 * size + small), 0.32 * share)

    def _write(self, frame: Pixels, time: float) -> None:
        for block in self._blocks(time):
            self._block(frame, *block)
        layout, credit = self.layout, self.ground.credit
        size = max(9, round(17 * layout.unit))
        if credit:
            x = layout.width - ink.text_width(credit, size, False) - 20 * layout.unit
            y = (
                layout.floor - 100 * layout.unit
                if layout.chart
                else layout.height - 34 * layout.unit
            )
            ink.write(frame, credit, (x, y), size, self._white, share=0.85)

    def _block(self, frame: Pixels, title: str, numbers: str, share: float) -> None:
        x, y = self.layout.words
        size, small, _ = self._sized(title, numbers)
        shaded = self._words != _INK
        ink.write(frame, title, (x, y), size, self._words, bold=True, share=share, shaded=shaded)
        below = (x, y + 1.35 * size)
        ink.write(frame, numbers, below, small, self._words, share=share, shaded=shaded)

    def _sized(self, title: str, numbers: str) -> tuple[int, int, float]:
        """The two sizes of a title and its numbers, and how wide they come out."""
        layout = self.layout
        room = layout.width * (0.88 if layout.width <= layout.height else 0.42)
        big = (64 if layout.chart else 84) * layout.unit
        size = _fitting(title, round(big), True, room)
        small = _fitting(numbers, round(0.52 * big), False, room)
        return (
            size,
            small,
            max(ink.text_width(title, size, True), ink.text_width(numbers, small, False)),
        )

    def _around_the_words(self) -> ink.Box:
        (x, y), words = self.layout.words, self.scene.words
        size, small, wide = self._sized(words.title, words.numbers)
        room = 0.4 * size
        return x - room, y - room, x + wide + room, y + 1.4 * size + small + room


def _fitting(words: str, size: int, bold: bool, room: float) -> int:
    """The size at which the words fit the room, never larger than asked."""
    wide = ink.text_width(words, size, bold) if words else 0
    return size if wide <= room else max(10, math.floor(size * room / wide))


def _thinned(line: Floats) -> Floats:
    """The line without points that fall on the same pixel as the one before."""
    if len(line) < 3:
        return line
    travelled = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))))
    steps = np.floor(travelled / 1.5)
    keep = np.concatenate(([True], np.diff(steps) > 0))
    keep[-1] = True
    return line[keep]
