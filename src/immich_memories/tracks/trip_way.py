"""The recorded way of a trip, as its opening map and the maps between its places show it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from immich_memories.route_map.totals import told_of_a_trip, trip_totals
from immich_memories.titles.map_way import MapWay, Place, Told
from immich_memories.tracks.library import TrackLibrary, track_library
from immich_memories.tracks.line import Line, metres_between
from immich_memories.tracks.routes import FilmRoutes, Role, Source
from immich_memories.tracks.saved_routes import load_film_routes


@dataclass(frozen=True)
class TripWay:
    """Which part of what was recorded belongs on which map of a trip film."""

    routes: FilmRoutes = field(repr=False)

    @property
    def whole(self) -> MapWay | None:
        """Everything that was recorded, for the opening."""
        return _way(piece.line for piece in self.routes.pieces)

    @property
    def is_the_trip(self) -> bool:
        """Whether the journey is the route, rather than a holiday with some outings."""
        return self.routes.role is Role.CENTRE

    def told(self, locale: str) -> Told:
        """How far it went and in how many days, a day of rest included; nothing where a
        length is in doubt."""
        if any(day.length_by is Source.DOUBTFUL for day in self.routes.days):
            return Told()
        metres = sum(day.metres for day in self.routes.days)
        dates = [date for day in self.routes.days for date in (day.day, *day.days)]
        days = (max(dates) - min(dates)).days + 1
        return Told(told_of_a_trip(metres, locale), trip_totals(metres, days, locale))

    def between(
        self,
        left: datetime | None,
        came_from: Place,
        arrived: datetime | None,
        destination: Place,
    ) -> MapWay | None:
        """What was travelled from the last picture of one place to the first of the next.

        None when that isn't the move itself, such as a walk before the train left.
        """
        if left is None or arrived is None:
            return None
        lines = self.routes.between(left, arrived)
        if not lines:
            return None
        # What the recording leaves open at both ends is less than half of the move.
        first, last = lines[0], lines[-1]
        unrecorded = _metres(came_from, (first.latitudes[0], first.longitudes[0])) + _metres(
            (last.latitudes[-1], last.longitudes[-1]), destination
        )
        return _way(lines) if unrecorded < _metres(came_from, destination) / 2 else None


def trip_way(folder: Path, library: TrackLibrary | None = None) -> TripWay | None:
    """The way saved beside a cut, read again from the owner's files; None without one."""
    routes = load_film_routes(folder, library or track_library())
    return TripWay(routes) if routes.days else None


def _way(lines: Iterable[Line]) -> MapWay | None:
    kept = tuple((line.latitudes, line.longitudes) for line in lines if len(line) > 1)
    return MapWay(kept) if kept else None


def _metres(one: Place, other: Place) -> float:
    return float(metres_between(*one, *other))
