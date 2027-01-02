"""A film's real routes: the matched recordings, laid out by day.

`FilmRoutes` is what a map draws from: the days worth one, what is special about each, and where
along the way its pictures were taken. It allows a map and never asks for one. Saved beside a cut
it holds which files and which minutes it uses, never a position: the geometry is read again from
the originals, so a track the owner deletes is gone from every later render too.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.security import write_secret_file
from immich_memories.tracks.events import Event
from immich_memories.tracks.line import Line, epoch
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.outings import Special, is_break
from immich_memories.tracks.pictures import (
    RoutePicture,
    When,
)
from immich_memories.tracks.rules import SportFamily

ROUTES_FILE = "tracks.private.json"
# Inside a recording, this long and this far without a point is a hole, not a route.
GAP_S = 300.0
GAP_M = 1_000.0


@dataclass(frozen=True)
class TrackPart:
    """The stretch of one file a piece uses, in seconds on the pictures' clock."""

    track_id: str
    clock_difference: float
    start: float
    end: float


@dataclass(frozen=True)
class RoutePiece:
    """One unbroken line of one day. `day` is the date where it was recorded.

    Every recording is a piece of its own. Joining two would draw a straight line across the map
    from where one stopped to where the next began.
    """

    day: date
    line: Line = field(repr=False)
    part: TrackPart


class Role(StrEnum):
    """What a film's routes are to it."""

    # The journey is the route: every day in it counts.
    CENTRE = "centre"
    # A holiday with some outings: the few that stood out.
    HIGHLIGHTS = "highlights"
    # A day that stood out, outside a trip.
    SINGLE_OUTING = "single_outing"
    NONE = "none"


@dataclass(frozen=True)
class RoutePlace:
    """A town or village itself, by Immich's own list, and the day's pictures that name it."""

    latitude: float = field(repr=False)
    longitude: float = field(repr=False)
    asset_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class RouteDay:
    """One day's route, what is special about it, and its pictures along the way.

    `day` is the first day of the film it touches, `days` all of them: a night out has two.
    """

    day: date
    pieces: tuple[RoutePiece, ...]
    sport: SportFamily
    metres: float
    # The device's own total where the file has one; None when nobody can say.
    climb: float | None
    # Who says how long the way is, and the seconds the device's timer ran.
    length_by: Source = Source.LINE
    timer: float | None = None
    days: tuple[date, ...] = ()
    special: tuple[Special, ...] = ()
    event: Event | None = None
    # False when the pictures were not prepared: then "no event" only means that nobody looked.
    event_checked: bool = True
    # How many pictures were taken on the way, and those of the day that the film shows,
    # in the order to choose from: the film's person first.
    pictures_taken: int = 0
    pictures: tuple[RoutePicture, ...] = ()
    # Those the film doesn't show, in the same order. Whoever shows one checks first whether it
    # may be: that it is on the route says nothing about that.
    others: tuple[RoutePicture, ...] = ()
    # Asked for once and kept with the day: the same film has the same names, Immich there or not.
    places: tuple[RoutePlace, ...] = ()
    # More than half the pictures of the day were taken on the way, including those left out.
    most_of_its_day: bool = False

    def place_of(self, picture: RoutePicture) -> tuple[float, float] | None:
        """Where on the route a picture belongs; None in a hole of the recording.

        A break is no hole: it goes on about where it stopped, so whoever took a picture then stood
        there, as in a pause inside one recording."""
        for piece in self.pieces:
            line = piece.line
            # Before the start is the start, after the finish the finish.
            moment = picture.at
            if picture.when is When.BEFORE and piece is self.pieces[0]:
                moment = line.start
            elif picture.when is When.AFTER and piece is self.pieces[-1]:
                moment = line.end
            if line.start <= moment <= line.end:
                return (
                    float(np.interp(moment, line.times, line.latitudes)),
                    float(np.interp(moment, line.times, line.longitudes)),
                )
        for one, other in pairwise(piece.line for piece in self.pieces):
            stopped = float(one.latitudes[-1]), float(one.longitudes[-1])
            went_on = float(other.latitudes[0]), float(other.longitudes[0])
            if one.end < picture.at < other.start:
                return stopped if is_break(other.start - one.end, stopped, went_on) else None
        return None


@dataclass(frozen=True)
class FilmRoutes:
    """The days of a film that may have a map, in order; times are on the pictures' clock.

    The positions are real, from the door to the door. A film in privacy mode shows invented
    places, so it must not draw these.
    """

    role: Role = Role.NONE
    days: tuple[RouteDay, ...] = ()
    # The film is about one event (`planning.one_event`).
    one_event: bool = False

    @property
    def pieces(self) -> tuple[RoutePiece, ...]:
        """Every line of every day."""
        return tuple(piece for day in self.days for piece in day.pieces)

    @property
    def most_special_first(self) -> tuple[RouteDay, ...]:
        """The days in the order they get a map while there is time: an event, then the one that
        stood out in the most ways, then the most photographed."""
        return tuple(sorted(self.days, key=_how_special))

    def between(self, start: datetime, end: datetime) -> tuple[Line, ...]:
        """What was travelled from one moment to another, such as from one picture to the next."""
        cut = (piece.line.between(epoch(start), epoch(end)) for piece in self.pieces)
        return tuple(line for line in cut if len(line) > 1)

    def save(self, folder: Path) -> None:
        """Keep the days, the files and the minutes used beside a cut. Of positions only those of
        the towns and villages on the way are written."""
        saved = {
            "version": 1,
            "role": self.role,
            "one_event": self.one_event,
            "days": [day_record(day) for day in self.days],
        }
        write_secret_file(folder / ROUTES_FILE, json.dumps(saved))


def _how_special(day: RouteDay) -> tuple[bool, int, int, date]:
    # Somewhere new is where every day of a journey goes.
    stood_out = set(day.special) - {Special.NEW_PLACE, Special.MOVED_ON}
    return day.event is None, -len(stood_out), -day.pictures_taken, day.day


def day_record(day: RouteDay) -> dict[str, Any]:
    """A day as JSON values: its pieces by the files and minutes they use, no position on them."""
    saved = asdict(replace(day, pieces=()))
    pieces = [asdict(piece.part) for piece in day.pieces]
    days = [each.isoformat() for each in day.days]
    return saved | {"day": day.day.isoformat(), "days": days, "pieces": pieces}


@dataclass(frozen=True)
class UsedTrack:
    """A recording chosen for the film, already on the pictures' clock; `day` is its outing's."""

    track_id: str
    line: Line = field(repr=False)
    clock_difference: float
    day: date

    def piece(self, line: Line) -> RoutePiece:
        part = TrackPart(self.track_id, self.clock_difference, line.start, line.end)
        return RoutePiece(self.day, line, part)


def lay_out(used: Iterable[UsedTrack]) -> tuple[RoutePiece, ...]:
    """The lines to draw, from start to finish, open where nothing was recorded."""
    return tuple(
        track.piece(line)
        for track in _without_overlap(sorted(used, key=lambda u: u.line.start))
        for line in _unbroken(track.line)
    )


def _without_overlap(used: Iterable[UsedTrack]) -> list[UsedTrack]:
    """Two recordings that overlap by a moment: the second starts where the first ends."""
    kept: list[UsedTrack] = []
    for track in used:
        if kept and track.line.start <= kept[-1].line.end:
            track = replace(track, line=track.line.part(track.line.times > kept[-1].line.end))
        if len(track.line) > 1:
            kept.append(track)
    return kept


def _unbroken(line: Line) -> list[Line]:
    """The line cut at its holes."""
    holes = (np.diff(line.times) > GAP_S) & (line.steps() > GAP_M)
    return [part for part in line.split(holes) if len(part) > 1]
