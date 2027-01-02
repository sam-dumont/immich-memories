"""The frames of a route map: the country, the way so far, the marker and the day's totals.

The two shots around it aren't here. They shrink into the map and open out of it as joins, from
the film's real frames; this says where on the frame their places are (`landing_spots`,
`opening_spots`). All that is written on the map goes with it, while the next shot grows.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cache
from itertools import product
from typing import NamedTuple

import numpy as np

from immich_memories.processing.join_canvas import JOIN_RATE
from immich_memories.processing.join_flights import LANDING_SPAN
from immich_memories.route_map.block import Block, Row
from immich_memories.route_map.buckets import STEPS
from immich_memories.route_map.course import Course
from immich_memories.route_map.gpu_view import Chip
from immich_memories.route_map.grounds import EVERY, Look, Mark, draw_beads, spread
from immich_memories.route_map.highlights import Highlight
from immich_memories.route_map.ink import Pixels, Text, ribbon
from immich_memories.route_map.journey import Label, Photo, Ride, Wait
from immich_memories.route_map.marks import point
from immich_memories.route_map.pace import FLIGHT_SECONDS, READ_SECONDS, WAIT_SECONDS
from immich_memories.route_map.pictures import Print
from immich_memories.route_map.series import SENSORS, Measured
from immich_memories.route_map.terrain import Terrain
from immich_memories.route_map.view import Above, Lens, Pose, Tilted, View, up_to_the_hills
from immich_memories.route_map.words import credit_lines, write
from immich_memories.titles.map_colours import MapInk
from immich_memories.titles.map_look import BLUE, ink_on
from immich_memories.titles.map_pins import (
    CLEAR,
    QUIET,
    SIDES,
    Box,
    Lettering,
    Pin,
    PinSpot,
    by_weight,
    clear_of,
    covers,
    draw_spots,
    outside,
    spot_of,
    with_room,
)
from immich_memories.tracks.line import Floats

__all__ = ["Painter", "Place", "Said", "label_of"]

Spots = list[tuple[float, float]]

# The towns named beside a way, and how near one of them is to it, in pixels of a frame 1080 on
# its short side: further off a name says little about the way.
_TOWNS, _NEAR_PX = 2, 90
# In pixels of a frame 1080 on its short side; metres above the ground.
_LINE_PX, _LIFT_M = 9.5, 8.0
# Around the middle of the marker, what no picture may cover.
_MARKER_PX = 22
# The totals come once the map stands still; the credit is there almost from the start.
_TOTALS_IN = 0.4
_CREDIT_FROM, _CREDIT_BY = 0.2, 0.7
# The figures that go with the marker are read anew this often, in seconds.
_TOLD_EVERY = 0.4
# A climb and its changing grade need to be legible on a phone, like the live figures.
_CLIMB = Lettering(0.078, "Bold", stack=True)
_SMALL_CLIMB = CLEAR._replace(stack=True)
_GRADE = Lettering(0.090, "Bold")
# A place comes up as the marker gets to it, in seconds.
_ARRIVES_IN = 0.5
# How often the moving map is looked at for a name that lies on the way, in seconds.
_LOOKED_AT = 0.2
# At the edge of the frame a name has gone once it is pushed this far, on a frame 1080 high.
_PUSHED_OUT = 24
# Words and places go softly as the next shot starts to grow, before it fills the frame.
_GONE_IN = 0.7


class Place(NamedTuple):
    """A town or village on the ground, and how many metres along the way it comes up."""

    name: str
    comes: float
    x: float
    y: float
    # The part of the way it is the name of, for one that isn't a town.
    part: Highlight | None = None
    # Where else its name can stand, and with fewer words, when there is no room for this.
    others: Sequence[Place] = ()
    quiet: bool = False

    @property
    def on_route(self) -> bool:
        """A measured part or a named stretch with alternative points along it."""
        return bool(self.part or self.others)


def _lettering(place: Place) -> Lettering:
    if place.part and place.part.what is Measured.HEIGHT and place.part.mean > 0:
        return _SMALL_CLIMB if place.quiet else _CLIMB
    return QUIET if place.quiet else CLEAR


def label_of(place: Place, size: tuple[int, int]) -> Label:
    """What the name of a place takes on a frame this large, above or below it."""
    spot = spot_of(
        Pin(0.0, 0.0, place.name, letters=_lettering(place)), (size[0] / 2, size[1] / 2), size
    )
    assert spot is not None
    half = (spot.letters.right - spot.letters.left) / 2
    comes = place.comes if not place.part or place.part.name else None
    return Label(place.x, place.y, half, half, size[1] / 2 - spot.letters.top, comes)


@dataclass(frozen=True)
class Said:
    """What the map says, a row each, and whom the ground is from. In the end that is the totals
    of the whole way, without the ones in doubt."""

    rows: Sequence[Row] = ()
    credit: str = ""
    marked: Sequence[Mark] = ()
    # The places on the way or beside it.
    places: Sequence[Place] = field(default=(), repr=False)
    # The way goes on after this map: its figures stay with the marker, and there are no totals.
    goes_on: bool = False

    def first(self) -> list[Place]:
        """The places, the one that matters most first: what a part of the way was like is told
        before a town is named."""
        towns = [place for place in self.places if not place.on_route]
        ranked = [towns[number] for number in by_weight(len(towns))]
        return [*(place for place in self.places if place.on_route), *ranked]


class Painter:
    """Draws any frame of a ride by itself."""

    def __init__(self, ride: Ride, terrain: Terrain, said: Said) -> None:
        self.ride = ride
        self._terrain, self._said = terrain, said
        self._tilted = ride.moment.tilted
        pose = ride.poses[0]
        self.size = (pose.width, pose.height)
        self._unit = min(self.size) / 1080
        rest = self._view(self._at_rest())
        self._rest = rest, rest.ground()
        self._ink = self._worked_out()
        self._block = Block(said.rows, ride.course.length, self.size, ride.corner)
        # Measuring every reading of the rows once keeps it out of the frame loop.
        self._block_box = self._block.box
        # The shades of the way are those of the graph that has some.
        graphs = [row.graph for row in said.rows if row.graph is not None]
        self._buckets = next((graph.buckets for graph in graphs if graph.buckets), None)
        self._pins, self._named = self._fit_names()
        self._labels_done = max(
            (self._leaves(place) for place in self._named.values()), default=0.0
        )
        # A part is only marked with the words that say what it is. A way that has shades shows
        # by them where it was fast or hard, and one with its grounds on it has no room for more:
        # there the graph has the mark.
        named = [place.part for place in self._named.values()]
        self._parts = [part for part in named if part and self._buckets is None]
        self._prints, self.hdr_prints, self.without_room = self._fit_prints()
        # Low behind the marker a view takes long to draw, and all of a wait is one.
        waiting = [self._view(self._waiting_at(since, wait.seconds)) for wait, since in ride.waits]
        self._stands = [
            self._rest,
            *((view, view.ground()) for view in waiting if view.pose != rest.pose),
        ]

    def __len__(self) -> int:
        return self.ride.frames

    @property
    def told(self) -> set[str]:
        """The names there is room for."""
        return set(self._named)

    @property
    def still(self) -> range:
        """The frames that are all the same: nothing moves, comes or goes on them."""
        ride = self.ride
        return range(
            min(
                math.ceil(
                    max(ride.rests + max(_TOTALS_IN, _ARRIVES_IN), self._labels_done) * ride.fps
                ),
                len(self),
            ),
            min(math.floor(ride.arrives * ride.fps) + 1, len(self)),
        )

    def frame(self, number: int) -> Pixels:
        view, frame = self._ground(number)
        here = float(self.ride.along[number])
        self._way(frame, view, 0.0, here)
        for since, until, look in (
            *self._said.marked,
            *(Mark(part.since, part.until) for part in self._parts if not self._said.marked),
        ):
            self._way(frame, view, since, min(until, here), look)
        words = self._words_at(number)
        frame = self._places(frame, number, words)
        for shown in self._prints:
            shown.draw(frame, number / self.ride.fps)
        self._block.draw(
            frame, here, self._ink, lambda row: self._graph_shows(row, number), self._parts
        )
        self._marker(frame, view, number)
        write(frame, words, self._ink)
        return frame

    def landing_spots(self) -> Spots:
        """Where the shot before was taken, for as long as it is on the map. A camera that starts
        close by doesn't see that place: the shot then goes to the marker, which sets off there."""
        seconds = min(LANDING_SPAN[1] / JOIN_RATE, self.ride.moment.seconds)
        frames = min(math.ceil(seconds * self.ride.fps) + 1, len(self))
        starts, comes = float(self.ride.along[0]), self.ride.moment.comes
        spots = self._spots(starts if comes is None else comes, range(frames))
        seen = all(0 < share < 1 for spot in spots for share in spot)
        return spots if seen else self._spots(starts, range(frames))

    def opening_spots(self) -> Spots:
        """Where the next shot was taken, while it opens."""
        frames = min(math.ceil(FLIGHT_SECONDS * self.ride.fps) + 1, len(self))
        moment = self.ride.moment
        opens = moment.ends if moment.opens is None else moment.opens
        return self._spots(opens, range(len(self) - frames, len(self)))

    def _spots(self, along: float, frames: range) -> Spots:
        wide, high = self.size
        spots = []
        for number in frames:
            at, _ = self._placed(self._lens(number), np.array([along]))
            x, y = at[0].tolist()
            # A place far outside would fling the shot across the film.
            spots.append((min(max(x / wide, -0.25), 1.25), min(max(y / high, -0.25), 1.25)))
        return spots

    def _ground(self, number: int) -> tuple[View, Pixels]:
        """The country on a frame. Where the camera stands still it is drawn once."""
        for view, ground in self._stands:
            if self.ride.poses[number] == view.pose:
                return view, ground.copy()
        view = self._view(number)
        return view, view.ground()

    @property
    def chip(self) -> Chip | None:
        """What draws the ground with kernels; from straight above, one warp does."""
        return self._terrain.chip if self._tilted else None

    def _view(self, number: int) -> View:
        pose = self.ride.poses[number]
        return Tilted(self._terrain, pose) if self._tilted else Above(self._terrain, pose)

    def _lens(self, number: int) -> View | Lens:
        """What says where things are on a frame, without drawing it."""
        pose = self.ride.poses[number]
        return Lens(pose) if self._tilted else Above(self._terrain, pose)

    def _placed(self, view: View | Lens, along: Floats) -> tuple[Floats, Floats]:
        x, y = self.ride.course.at(along)
        return view.place(x, y, self._terrain.height_at(x, y) + _LIFT_M)

    def _standing(self, view: View | Lens, places: Sequence[Place]) -> Floats:
        """Where on a frame places stand that are not on the way itself."""
        x = np.array([place.x for place in places])
        y = np.array([place.y for place in places])
        at, _ = view.place(x, y, self._terrain.height_at(x, y) + _LIFT_M)
        return at

    def _way(
        self,
        frame: Pixels,
        view: View,
        since: float,
        until: float,
        look: Look | None = None,
    ) -> None:
        """A part of the way, thinner where it is further off, or what marks a part of it."""
        if look is Look.STONES:
            self._beads(frame, view, since, until, look)
            return
        course, pose = self.ride.course, view.pose
        step = max(8.0, 3 * pose.distance / pose.focal)
        buckets = None if look else self._buckets
        for along in _in_steps(course, since, until, step):
            x, y = course.at(along)
            z = self._terrain.height_at(x, y) + _LIFT_M
            at, away = view.place(x, y, z)
            line, wide, seen = up_to_the_hills(
                np.column_stack([at, along]), self._wide(pose, away), view.clear(x, y, z)
            )
            at, along = line[:, :2], line[:, 2]
            steps = [buckets.at(along) == step for step in range(STEPS)] if buckets else ()
            ribbon(
                frame, at, wide, seen, self._unit, self._ink,
                marked=look is not None, steps=steps, chip=self.chip,
            )  # fmt: skip
        if look is Look.LOOSE:
            self._beads(frame, view, since, until, look)

    def _wide(self, pose: Pose, away: Floats) -> Floats:
        """How wide the way is on a frame where it is so far away."""
        thick = _LINE_PX * self._unit
        wide = thick * (pose.distance / np.maximum(away, 50)) ** 0.8
        return np.where(away < 80, 0.0, np.clip(wide, 0.35 * thick, 2.2 * thick))

    def _beads(self, frame: Pixels, view: View, since: float, until: float, look: Look) -> None:
        """The beads of a part of the way, as far apart on the ground as they look right on the
        map at rest."""
        rest, pose = self._rest[0].pose, view.pose
        far = rest.distance / rest.focal
        every = EVERY * _LINE_PX * self._unit * far
        along, sizes = spread(since, until, every, far / (pose.distance / pose.focal))
        if not len(along):
            return
        x, y = self.ride.course.at(along)
        z = self._terrain.height_at(x, y) + _LIFT_M
        at, away = view.place(x, y, z)
        seen = view.clear(x, y, z) >= 0
        draw_beads(frame, at, self._wide(pose, away) * sizes * seen, look, self._ink)

    def _at_rest(self) -> int:
        return min(int(self.ride.arrives * self.ride.fps), len(self) - 1)

    def _worked_out(self) -> MapInk:
        """The ink for the ground the way crosses, where the map comes to rest."""
        view, ground = self._rest
        at, _ = self._placed(view, np.linspace(0, self.ride.course.length, 900))
        inside = np.all((at > 1) & (at < np.array(self.size) - 2), axis=1)
        spots = at[inside].astype(int)
        return ink_on(ground[spots[:, 1], spots[:, 0]], BLUE)

    def _passes(self, place: Place) -> bool:
        """A point belongs to the piece that reaches it. An effort can span several pieces."""
        if place.part and not place.part.name:
            return True
        start = float(self.ride.along[0])
        if start > 0 and place.comes <= start:
            return False
        return not self._said.goes_on or place.comes <= self.ride.moment.ends

    def _fit_names(self) -> tuple[list[Pin], dict[str, Place]]:
        moving = self._places_with_room()
        ride = self.ride
        if not ride.follows or len(moving[1]) == len(self._said.places):
            return moving
        # A turn can take the line through every side of a name. Try the same passage
        # on the landing view, without changing when the marker arrives or pauses.
        self.ride = ride.overview()
        fixed = self._places_with_room()
        if fixed[1].keys() > moving[1].keys():
            return fixed
        self.ride = ride
        return moving

    def _visible_way(self, place: Place, rest: View | Lens, way: Floats) -> Floats:
        # A shorter label can stand where the line will only be drawn after it has gone.
        if not place.quiet:
            return way
        last = min(len(self) - 1, math.ceil(self._leaves(place) * self.ride.fps))
        return self._placed(rest, np.linspace(0, self.ride.along[last], 600))[0]

    def _places_with_room(self) -> tuple[list[Pin], dict[str, Place]]:
        """The places that have room for a name where the map comes to rest."""
        ranked = [place for place in self._said.first() if self._passes(place)]
        if not ranked:
            return [], {}
        best = self._fit_order(ranked)
        # A first choice can take the only free side of the next bend. Give that
        # bend first pick only if every name already placed still fits.
        for i, place in enumerate(ranked):
            if not i or not place.on_route or place.name in best[1]:
                continue
            other = self._fit_order([place, *ranked[:i], *ranked[i + 1 :]])
            if other[1].keys() > best[1].keys():
                best = other
        return best

    def _fit_order(self, ranked: Sequence[Place]) -> tuple[list[Pin], dict[str, Place]]:
        places, whose, pins = _choices(ranked, self._unit)
        named: dict[int, Place] = {}
        rest = self._lens(self._at_rest())
        at = self._standing(rest, places)
        # Here the marker brings the places up, not the camera, so the map at rest is the only view.
        views = [(1.0, [(float(x), float(y)) for x, y in at])]
        way, _ = self._placed(rest, np.linspace(0, self.ride.course.length, 600))
        taken = [Box(*line.box) for line in self._credit_lines()]
        if (block := self._block_box) is not None:
            taken.append(block)
        moves_clear = self._clear_on_the_way(places)

        near = _NEAR_PX * self._unit

        def clear(pin: Pin, which: int) -> bool:
            if whose[which] in named:
                return False
            if not ranked[whose[which]].on_route and (
                sum(not ranked[i].on_route for i in named) >= _TOWNS
                or np.hypot(*(way - at[which]).T).min() > near
            ):
                return False
            # A name pushed in from the edge would hardly show (`_places`): no room on that side.
            spot = spot_of(pin, views[0][1][which], self.size)
            if (
                spot is None
                or spot.pushed > 0
                or outside(spot, self.size)
                or spot.letters.bottom > self.size[1] * 0.98
            ):
                return False
            if moves_clear(pin, which):
                named[whose[which]] = places[which]
                return True
            return False

        @cache
        def frames(place: Place) -> set[int]:
            return {n for n in range(len(self)) if self._visibility(place, n) > 0}

        def together(i: int, j: int) -> bool:
            # Try all positions of a caption against the same frames, fades and pauses included.
            first, second = (frames(places[k]._replace(others=())) for k in (i, j))
            return not first.isdisjoint(second)

        kept = with_room(
            pins,
            views,
            taken,
            self.size,
            lambda i: self._visible_way(places[i], rest, way),
            clear,
            together,
        )
        return kept, {place.name: place for place in named.values()}

    def _fit_prints(self) -> tuple[list[Print], list[Print], list[Wait]]:
        """Fit each picture once. The encoder adds HDR prints after it lifts the map to 16 bits."""
        ordinary, hdr, missed = [], [], []
        for wait, since in self.ride.waits:
            if wait.picture is None:
                continue
            shown = self._with_room(wait.picture, since)
            if shown is None:
                missed.append(wait)
            elif shown.pixels.dtype == np.int16:
                hdr.append(shown)
            else:
                ordinary.append(shown)
        return ordinary, hdr, missed

    def _with_room(self, picture: Photo, since: float) -> Print | None:
        """The picture beside its place, where the marker waits for it from that second on; None
        without room."""
        number = self._waiting_at(since, WAIT_SECONDS)
        lens, here = self._lens(number), float(self.ride.along[number])
        way, away = self._placed(lens, np.linspace(0.0, here, 600))
        inside = (away > 0) & np.all((way > 0) & (way < self.size), axis=1)
        [spot], _ = self._placed(lens, np.array([here]))
        x, y = spot.tolist()
        marker = _MARKER_PX * self._unit
        keeps_off = [Box(x - marker, y - marker, x + marker, y + marker)]
        keeps_off += [Box(*line.box) for line in self._credit_lines()]
        if (block := self._block_box) is not None:
            keeps_off.append(block)
        for pin in self._pins:
            place = self._named[pin.name or ""]
            [at] = self._standing(lens, [place]).tolist()
            name = spot_of(pin, (at[0], at[1]), self.size)
            if name is not None and self._visibility(place, number) > 0:
                keeps_off.append(name.letters)
        return Print.beside(
            picture,
            since,
            (x, y),
            self.size,
            way=way[inside],
            keeps_off=keeps_off,
            seed=f"{self.ride.moment.seed}|{number}",
        )

    def _waiting_at(self, since: float, lasts: float) -> int:
        """A frame in the middle of a wait, when everything stands."""
        return min(round((since + lasts / 2) * self.ride.fps), len(self) - 1)

    def _clear_on_the_way(self, places: Sequence[Place]) -> Callable[[Pin, int], bool]:
        """Whether a name never lies on the way or the marker while the camera still moves, from
        when it comes up: a side that is free on the map at rest may not be before."""
        ride = self.ride
        moving = []
        for number in range(0, self._at_rest(), max(1, round(_LOOKED_AT * ride.fps))):
            if ride.poses[number] == ride.poses[self._at_rest()]:
                continue
            lens, here = self._lens(number), float(ride.along[number])
            way, _ = self._placed(lens, np.linspace(0, here, 600))
            moving.append((number, self._standing(lens, places), way))

        def clear(pin: Pin, which: int) -> bool:
            for number, standing, way in moving:
                at = float(standing[which][0]), float(standing[which][1])
                spot = spot_of(pin, at, self.size)
                # A name that the edge pushes onto its place is on its way out.
                if spot is None or spot.pushed > 0:
                    continue
                if self._visibility(places[which], number) > 0 and covers(
                    pin, at=at, size=self.size, way=way
                ):
                    return False
            return True

        return clear

    def _places(self, frame: Pixels, number: int, words: Sequence[tuple[Text, float]]) -> Pixels:
        stays = 1 - _step((number / self.ride.fps - self.ride.arrives) / _GONE_IN)
        lens = self._lens(number)
        spots = []
        for pin in self._pins:
            place = self._named[pin.name or ""]
            at = self._standing(lens, [place])
            where = float(at[0][0]), float(at[0][1])
            spot = spot_of(pin, where, self.size)
            shows = stays * self._visibility(place, number)
            # A name goes before the edge pushes it onto its place, and while it passes under words.
            if spot is not None and shows > 0:
                shows *= max(0.0, 1 - spot.pushed / (_PUSHED_OUT * self._unit))
                for line, there in words:
                    clear = clear_of(spot.letters, Box(*line.box), self.size)
                    shows *= 1 - there * (1 - clear)
            spots.append((spot, shows))
        if grade := self._grade(number, spots):
            spots.append((grade, 1.0))
        return draw_spots(frame, spots, self._ink)

    def _reading(self, seconds: float) -> float:
        """Read anew every so often. Nobody can read a figure that is new on every frame."""
        since = int(seconds / _TOLD_EVERY) * _TOLD_EVERY
        return float(self.ride.along[min(round(since * self.ride.fps), len(self) - 1)])

    def _grade_at(self, number: int) -> float | None:
        ride = self.ride
        seconds, here = number / ride.fps, float(ride.along[number])
        if not FLIGHT_SECONDS < seconds < ride.rests:
            return None
        if any(
            start <= seconds < start + w.seconds for w, start in ride.waits if w.picture is not None
        ):
            return None
        for place in self._named.values():
            part = place.part
            if part and part.since <= here < part.until:
                return part.grade(ride.course, max(part.since, self._reading(seconds)))
        return None

    def _grade(self, number: int, spots: Sequence[tuple[PinSpot | None, float]]) -> PinSpot | None:
        if (grade := self._grade_at(number)) is None:
            return None
        here = float(self.ride.along[number])
        taken = [spot.letters for spot, share in spots if spot and share > 0]
        taken += [Box(*line.box) for line in self._credit_lines()]
        if (block := self._block_box) is not None:
            taken.append(block)
        way, _ = self._placed(self._lens(number), np.linspace(0.0, here, 600))
        at = float(way[-1, 0]), float(way[-1, 1])
        # A bend and the climb name can take every side. Try one letter farther out.
        near = 18 * self._unit
        for gap, side in product((near, near + _CLIMB.share * min(self.size)), SIDES):
            pin = Pin(0, 0, f"{grade:+.0%}", side=side, gap=gap, letters=_GRADE)
            spot = spot_of(pin, at, self.size)
            if not spot or spot.pushed or spot.letters.bottom > self.size[1] * 0.98:
                continue
            if covers(pin, at=at, size=self.size, way=way):
                continue
            if all(clear_of(spot.letters, box, self.size) >= 1 for box in taken):
                return spot
        return None

    def _visibility(self, place: Place, number: int) -> float:
        """Names belong to one passage. Efforts last for the measured stretch."""
        part = place.part
        if not part or part.what not in SENSORS.values():
            if place.comes <= self.ride.moment.starts and self.ride.moment.starts > 0:
                return 0.0
            elapsed = number / self.ride.fps
            leaves = _step((self._leaves(place) - elapsed) / _ARRIVES_IN)
            return self._come(place.comes, number) * leaves
        ride = self.ride
        if ride.along[0] >= part.until or ride.along[-1] <= part.since:
            return 0.0
        # The marker can stop to let the viewer read, just past the last measured point.
        first, last = np.searchsorted(ride.along, [part.since, part.until]) / ride.fps
        for wait, start in ride.waits:
            if wait.tells and wait.metre == part.until:
                last = max(last, start + wait.seconds)
        now = number / ride.fps
        return _step(1 + min(now - first, last - now) / _ARRIVES_IN)

    def _leaves(self, place: Place) -> float:
        """Leave time for a name and its reading pause without extending the shot."""
        ride = self.ride
        metre = min(place.comes, float(ride.along[-1])) - 1.0
        since = float(np.searchsorted(ride.along, metre)) / ride.fps
        until = since + READ_SECONDS
        for wait, start in ride.waits:
            if wait.tells == place.name or (
                wait.tells and wait.tells.startswith(place.name + " · ")
            ):
                until = max(until, start + wait.seconds)
        return until + _ARRIVES_IN

    def _come(self, metre: float, number: int) -> float:
        """How much of a place shows: nothing before the marker is there."""
        if self._said.goes_on and metre > self.ride.moment.ends:
            return 0.0
        # Measured along another line, the last place may lie a little past the end.
        metre = min(metre, float(self.ride.along[-1])) - 1.0
        came = int(np.searchsorted(self.ride.along, metre))
        return _step((number - came) / self.ride.fps / _ARRIVES_IN) if number >= came else 0.0

    def _marker(self, frame: Pixels, view: View, number: int) -> None:
        # It goes out under the shot that opens on it.
        opening = number / self.ride.fps - self.ride.arrives
        share = 1 - _step((opening - 0.16) / 0.14)
        if share > 0:
            at, _ = self._placed(view, np.array([self.ride.along[number]]))
            point(frame, at[0], self._unit, self._ink, share)

    def _words_at(self, number: int) -> list[tuple[Text, float]]:
        """The words of a frame, each line with how much of it shows."""
        seconds, ride = number / self.ride.fps, self.ride
        stays = 1 - _step((seconds - ride.arrives) / _GONE_IN)
        told = 0.0 if self._said.goes_on else _step((seconds - ride.rests) / _TOTALS_IN) * stays
        named = _step((seconds - _CREDIT_FROM) / (_CREDIT_BY - _CREDIT_FROM)) * stays
        words = [(line, told) for line in self._block.totals() if line.words]
        words += [(line, named) for line in self._credit_lines()]
        comes, goes = self._going_shows(seconds)
        if comes * goes > 0:
            along = self._reading(seconds)
            shows = min(comes, goes) * stays
            words += [(line, shows) for line in self._block.told(along) if line.words]
        return words

    def _going_shows(self, seconds: float) -> tuple[float, float]:
        """How much of what goes with the marker has come, and how much hasn't gone."""
        return (
            _step((seconds - FLIGHT_SECONDS) / _TOTALS_IN),
            1.0 if self._said.goes_on else _step((self.ride.rests - seconds) / _TOTALS_IN),
        )

    def _graph_shows(self, row: Row, number: int) -> float:
        seconds = number / self.ride.fps
        comes, goes = self._going_shows(seconds)
        stays = 1 - _step((seconds - self.ride.arrives) / _GONE_IN)
        return comes * stays * (1.0 if row.stays else goes)

    def _credit_lines(self) -> list[Text]:
        return credit_lines(self._said.credit, self.size, self.ride.corner)


def _choices(ranked: Sequence[Place], unit: float) -> tuple[list[Place], list[int], list[Pin]]:
    """Try a wider gap, up to one letter high, before giving up a named stretch."""
    places, whose, pins = [], [], []
    for number, place in enumerate(ranked):
        gaps = (0, 0.5, 1) if place.on_route else (0,)
        for wrap, gap in product((False, True), gaps):
            for each in (place, *place.others):
                if wrap and (not place.on_route or " · " in each.name or " " not in each.name):
                    continue
                letters = _lettering(each)._replace(wrap=wrap)
                places.append(each)
                whose.append(number)
                pins.append(
                    Pin(
                        0.0,
                        0.0,
                        each.name,
                        letters=letters,
                        gap=gap * letters.share * 1080 * unit,
                    )
                )
    return places, whose, pins


def _in_steps(course: Course, since: float, until: float, step: float) -> list[Floats]:
    """A part of the course, a row of places along it for each of its pieces, `step` metres apart:
    the same places on every frame, so that nothing crawls."""
    pieces = []
    for first, after in zip(course.starts, [*course.starts[1:], len(course.along)], strict=True):
        begins = max(since, float(course.along[first]))
        ends = min(until, float(course.along[after - 1]))
        if ends <= begins:
            continue
        inside = np.arange(math.floor(begins / step) + 1, math.ceil(ends / step)) * step
        inside = inside[(inside > begins) & (inside < ends)]
        pieces.append(np.concatenate(([begins], inside, [ends])))
    return pieces


def _step(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)
