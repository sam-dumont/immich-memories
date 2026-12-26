"""What one route map shows: everything its drawing needs, and nothing it has to look up."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import chain
from typing import Self

from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.ink import Colour, Pixels
from immich_memories.route_map.motion import Moments, Ride
from immich_memories.tracks.figures import Figures
from immich_memories.tracks.line import Line


class Look(StrEnum):
    """The ways a route can be drawn."""

    # The satellite map from above: it comes down to the marker, and back up to the whole day.
    MAP = "map"
    # Behind the marker, over ground that runs to the horizon.
    FOLLOW = "follow"
    # The map, and under it the climbs with the pictures standing on them.
    PROFILE = "profile"
    # A drawn map with contours, no satellite pictures.
    PAPER = "paper"


@dataclass(frozen=True, eq=False)
class Stop:
    """A picture and the distance along the course where it was taken."""

    picture: Pixels = field(repr=False)
    metres: float


@dataclass(frozen=True, eq=False)
class OtherDay:
    """Another day of the same journey, drawn quietly beside the one the map is about."""

    course: Course
    colour: Colour
    past: bool


@dataclass(frozen=True)
class Words:
    """The title, and the few numbers under it; `closing` replaces both on the last view."""

    title: str
    numbers: str
    closing: tuple[str, str] | None = None


@dataclass(frozen=True, eq=False)
class Scene:
    """One route map: `stops` in the order they are shown, with `moments` for each.

    `whole` ends the map on the entire journey rather than on this day.
    """

    plane: Plane = field(repr=False)
    course: Course
    stops: tuple[Stop, ...]
    moments: Moments
    # When the marker is where, at one fraction of the recording's own time.
    ride: Ride
    look: Look
    colour: Colour
    words: Words = field(repr=False)
    # The day's own, and the whole journey's on the map that closes it.
    figures: Figures
    total: Figures | None = None
    others: tuple[OtherDay, ...] = ()
    whole: bool = False

    @classmethod
    def of(
        cls,
        lines: Sequence[Line],
        stops: Sequence[Stop],
        moments: Moments,
        *,
        look: Look,
        colour: Colour,
        words: Words,
        figures: Figures,
        total: Figures | None = None,
        others: Sequence[tuple[Sequence[Line], Colour, bool]] = (),
        whole: bool = False,
    ) -> Self:
        if len(stops) != len(moments.enters):
            raise ValueError("Every picture of a route map needs its moment")
        if [stop.metres for stop in stops] != sorted(stop.metres for stop in stops):
            raise ValueError("The pictures of a route map go in the route's order")
        plane = Plane.around(chain.from_iterable((lines, *(row[0] for row in others))))
        course = Course.of(lines, plane).smoothed_altitudes()
        moments, ride = moments.ridden(course.legs([stop.metres for stop in stops]))
        return cls(
            plane,
            course,
            tuple(stops),
            moments,
            ride,
            look,
            colour,
            words,
            figures,
            total,
            tuple(OtherDay(Course.of(row, plane), tint, past) for row, tint, past in others),
            whole and bool(others),
        )

    def on_paper(self) -> Self:
        """The same map for when there are no satellite pictures; its climbs stay under it."""
        return replace(self, look=Look.PROFILE if self.look is Look.PROFILE else Look.PAPER)
