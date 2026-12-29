"""A film's routes on their way to the render worker that draws its maps, and back into routes.

Saved beside a cut, a route is the files and the minutes it uses, never a position. A worker has
no track files, so it gets the lines themselves: only those of the days a map shows, without the
name of their file. It holds them in memory for the film and writes them nowhere.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

import numpy as np

from immich_memories.tracks.line import Line
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, TrackPart, day_record
from immich_memories.tracks.saved_routes import day_from_record

__all__ = ["received_routes", "sent_routes"]


def sent_routes(routes: FilmRoutes, shown: Callable[[RouteDay], bool]) -> dict[str, Any] | None:
    """The days a map shows as JSON values; None without any."""
    days = [_day(day) for day in routes.days if shown(day)]
    return {"role": str(routes.role), "days": days} if days else None


def _day(day: RouteDay) -> dict[str, Any]:
    # What it knows of pictures the film doesn't show stays here.
    known = day_record(replace(day, others=()))
    return known | {"pieces": [_line(piece.line) for piece in day.pieces]}


def _line(line: Line) -> dict[str, list[float | None]]:
    return {
        "times": line.times.tolist(),
        "latitudes": line.latitudes.tolist(),
        "longitudes": line.longitudes.tolist(),
        # JSON has no word for a height the device didn't write.
        "altitudes": [None if np.isnan(at) else at for at in line.altitudes.tolist()],
    }


def received_routes(record: Mapping[str, Any]) -> FilmRoutes:
    """What `sent_routes` wrote. Raises `ValueError` for anything else, and never says a place."""
    try:
        days = tuple(
            day_from_record(day, [_piece(piece) for piece in day["pieces"]])
            for day in record["days"]
        )
        return FilmRoutes(Role(record["role"]), days)
    except (AttributeError, KeyError, TypeError, ValueError):
        # Its own words could hold a position.
        raise ValueError("The film's routes can't be read") from None


def _piece(piece: Mapping[str, Any]) -> tuple[Line, TrackPart]:
    columns = (piece[name] for name in ("times", "latitudes", "longitudes", "altitudes"))
    line = Line(*(np.array(column, dtype=np.float64) for column in columns))
    sizes = {len(line.times), len(line.latitudes), len(line.longitudes), len(line.altitudes)}
    if len(sizes) != 1 or len(line) < 2:
        raise ValueError("A line has the same number of each value")
    return line, TrackPart("", 0.0, line.start, line.end)
