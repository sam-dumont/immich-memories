"""The frames of a route map: the country, the way so far, the marker and the day's totals.

The two shots around it aren't here. They shrink into the map and open out of it as joins, from
the film's real frames; this says where on the frame their places are (`landing_spots`,
`opening_spots`). All that is written on the map goes with it, while the next shot grows.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from immich_memories.processing.join_canvas import JOIN_RATE
from immich_memories.processing.join_flights import LANDING_SPAN
from immich_memories.route_map.course import Course
from immich_memories.route_map.ink import Pixels, Text, ribbon
from immich_memories.route_map.journey import Ride
from immich_memories.route_map.marks import point
from immich_memories.route_map.pace import FLIGHT_SECONDS
from immich_memories.route_map.terrain import Terrain
from immich_memories.route_map.view import Above, Lens, Tilted, View
from immich_memories.route_map.words import credit_lines, in_corner, quietest, write
from immich_memories.titles.map_colours import MapInk
from immich_memories.titles.map_look import BLUE, ink_on
from immich_memories.titles.map_pins import (
    CLEAR,
    Box,
    Pin,
    by_weight,
    clear_of,
    covers,
    draw_spots,
    outside,
    spot_of,
    with_room,
)
from immich_memories.tracks.line import Floats

__all__ = ["Painter", "Place", "Said"]

Spots = list[tuple[float, float]]

# In pixels of a frame 1080 on its short side; metres above the ground.
_LINE_PX, _LIFT_M = 9.5, 8.0
# The totals come once the map stands still; the credit is there almost from the start.
_TOTALS_IN = 0.4
_CREDIT_FROM, _CREDIT_BY = 0.2, 0.7
# The one figure that goes with the marker is read anew this often, in seconds.
_TOLD_EVERY = 0.4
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


@dataclass(frozen=True)
class Said:
    """What the map says once it stands still, a line each, and whom the ground is from. That is
    the totals of the whole way, without the ones in doubt, or the one thing worth telling of a
    part of it."""

    totals: Sequence[str] = ()
    credit: str = ""
    # Parts of the way to mark, from metre to metre along it.
    marked: Sequence[tuple[float, float]] = ()
    # The places on the way or beside it.
    places: Sequence[Place] = field(default=(), repr=False)
    # What is told while the marker goes, for the part of the way from metre to metre.
    going: Callable[[float, float], str] | None = field(default=None, repr=False)


class Painter:
    """Draws any frame of a ride by itself."""

    def __init__(self, ride: Ride, terrain: Terrain, said: Said) -> None:
        self.ride = ride
        self._terrain, self._said = terrain, said
        self._tilted = ride.moment.tilted
        pose = ride.poses[0]
        self.size = (pose.width, pose.height)
        self._unit = min(self.size) / 1080
        self._ink, ground = self._worked_out()
        way, _ = self._placed(self._lens(self._at_rest()), np.linspace(0, ride.course.length, 900))
        self._corner = quietest(said.totals, ground, way, self._ink)
        self._going = self._told_on_the_way()
        self._pins, self._named = self._places_with_room()

    def __len__(self) -> int:
        return self.ride.frames

    @property
    def still(self) -> range:
        """The frames that are all the same: nothing moves, comes or goes on them."""
        ride = self.ride
        return range(
            min(math.ceil((ride.rests + max(_TOTALS_IN, _ARRIVES_IN)) * ride.fps), len(self)),
            min(math.floor(ride.arrives * ride.fps) + 1, len(self)),
        )

    def frame(self, number: int) -> Pixels:
        view = self._view(number)
        frame = view.ground()
        here = float(self.ride.along[number])
        self._way(frame, view, 0.0, here)
        for starts, ends in self._said.marked:
            self._way(frame, view, starts, min(ends, here), marked=True)
        words = self._words_at(number)
        frame = self._places(frame, number, words)
        self._marker(frame, view, number)
        write(frame, words, self._ink)
        return frame

    def landing_spots(self) -> Spots:
        """Where the shot before was taken, for as long as it is on the map."""
        seconds = min(LANDING_SPAN[1] / JOIN_RATE, self.ride.moment.seconds)
        frames = min(math.ceil(seconds * self.ride.fps) + 1, len(self))
        return self._spots(self.ride.moment.starts, range(frames))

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
        *,
        marked: bool = False,
    ) -> None:
        """A part of the way, thinner where it is further off."""
        course, pose = self.ride.course, view.pose
        step = max(8.0, 3 * pose.distance / pose.focal)
        for x, y in _in_steps(course, since, until, step):
            z = self._terrain.height_at(x, y) + _LIFT_M
            at, away = view.place(x, y, z)
            thick = _LINE_PX * self._unit
            wide = thick * (pose.distance / np.maximum(away, 50)) ** 0.8
            wide = np.clip(wide, 0.35 * thick, 2.2 * thick)
            wide[away < 80] = 0
            seen = view.seen(x, y, z)
            # A single point in the shade of a crest isn't a hill.
            seen = seen | np.roll(seen, 1) | np.roll(seen, -1)
            ribbon(
                frame,
                at,
                wide,
                seen,
                self._unit,
                self._ink,
                marked=marked,
            )

    def _at_rest(self) -> int:
        return min(int(self.ride.arrives * self.ride.fps), len(self) - 1)

    def _worked_out(self) -> tuple[MapInk, Pixels]:
        """The ink for the ground the way crosses, where the map comes to rest, and that ground."""
        view = self._view(self._at_rest())
        ground = view.ground()
        at, _ = self._placed(view, np.linspace(0, self.ride.course.length, 900))
        inside = np.all((at > 1) & (at < np.array(self.size) - 2), axis=1)
        spots = at[inside].astype(int)
        return ink_on(ground[spots[:, 1], spots[:, 0]], BLUE), ground

    def _places_with_room(self) -> tuple[list[Pin], dict[str, Place]]:
        """The places that have room for a name where the map comes to rest."""
        said = self._said.places
        if not said:
            return [], {}
        places = [said[number] for number in by_weight(len(said))]
        pins = [Pin(0.0, 0.0, place.name, letters=CLEAR) for place in places]
        rest = self._lens(self._at_rest())
        at = self._standing(rest, places)
        # Here the marker brings the places up, not the camera, so the map at rest is the only view.
        views = [(1.0, [(float(x), float(y)) for x, y in at])]
        way, _ = self._placed(rest, np.linspace(0, self.ride.course.length, 600))
        words = [*self._lines(self._said.totals), *self._credit_lines()]
        taken = [Box(*line.box) for line in words if line.words]
        moves_clear = self._clear_on_the_way(places)

        def clear(pin: Pin, which: int) -> bool:
            # A name pushed in from the edge would hardly show (`_places`): no room on that side.
            spot = spot_of(pin, views[0][1][which], self.size)
            if spot is None or spot.pushed > 0 or outside(spot, self.size):
                return False
            return moves_clear(pin, which)

        kept = with_room(pins, views, taken, self.size, way, clear)
        return kept, {place.name: place for place in places}

    def _clear_on_the_way(self, places: Sequence[Place]) -> Callable[[Pin, int], bool]:
        """Whether a name never lies on the way or the marker while the camera still moves, from
        when it comes up: a side that is free on the map at rest may not be before."""
        ride = self.ride
        moving = []
        for number in range(0, self._at_rest(), max(1, round(_LOOKED_AT * ride.fps))):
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
                if self._come(places[which].comes, number) > 0 and covers(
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
            shows = stays * self._come(place.comes, number)
            # A name goes before the edge pushes it onto its place, and while it passes under words.
            if spot is not None and shows > 0:
                shows *= max(0.0, 1 - spot.pushed / (_PUSHED_OUT * self._unit))
                for line, there in words:
                    clear = clear_of(spot.letters, Box(*line.box), self.size)
                    shows *= 1 - there * (1 - clear)
            spots.append((spot, shows))
        return draw_spots(frame, spots, self._ink)

    def _come(self, metre: float, number: int) -> float:
        """How much of a place shows: nothing before the marker is there."""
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
        told = _step((seconds - ride.rests) / _TOTALS_IN) * stays
        named = _step((seconds - _CREDIT_FROM) / (_CREDIT_BY - _CREDIT_FROM)) * stays
        words = [(line, told) for line in self._lines(self._said.totals)]
        words += [(line, named) for line in self._credit_lines()]
        slot = int(seconds / _TOLD_EVERY)
        if slot < len(self._going) and self._going[slot]:
            comes = _step((seconds - FLIGHT_SECONDS) / _TOTALS_IN)
            goes = _step((ride.rests - seconds) / _TOTALS_IN)
            # Where the first of the totals will stand.
            lines = self._lines((self._going[slot], *self._said.totals[1:]))
            words.append((lines[0], min(comes, goes)))
        return words

    def _told_on_the_way(self) -> list[str]:
        """The one figure that goes with the marker, anew every so often: not on every frame,
        where nobody could read it."""
        going, ride = self._said.going, self.ride
        if going is None:
            return []
        told: list[str] = []
        for slot in range(math.ceil(ride.rests / _TOLD_EVERY)):
            ends = [min(round((slot + n) * _TOLD_EVERY * ride.fps), len(self) - 1) for n in (0, 1)]
            since, until = (float(ride.along[end]) for end in ends)
            told.append(going(since, until) if until > since else told[-1] if told else "")
        return told

    def _lines(self, words: Sequence[str]) -> list[Text]:
        return in_corner(words, self.size, self._corner)

    def _credit_lines(self) -> list[Text]:
        return credit_lines(self._said.credit, self.size, self._corner)


def _in_steps(
    course: Course, since: float, until: float, step: float
) -> list[tuple[Floats, Floats]]:
    """A part of the course, a row of places for each of its pieces, `step` metres apart:
    the same places on every frame, so that nothing crawls."""
    pieces = []
    for first, after in zip(course.starts, [*course.starts[1:], len(course.along)], strict=True):
        begins = max(since, float(course.along[first]))
        ends = min(until, float(course.along[after - 1]))
        if ends <= begins:
            continue
        inside = np.arange(math.floor(begins / step) + 1, math.ceil(ends / step)) * step
        inside = inside[(inside > begins) & (inside < ends)]
        x, y = course.at(np.concatenate(([begins], inside, [ends])))
        pieces.append((x, y))
    return pieces


def _step(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)
