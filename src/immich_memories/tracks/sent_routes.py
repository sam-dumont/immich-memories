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

from immich_memories.tracks.line import COLUMNS, OF_THE_BODY, Line, Zones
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


def _line(line: Line) -> dict[str, Any]:
    # JSON has no word for what the device didn't write.
    columns = {name: getattr(line, name).tolist() for name in COLUMNS}
    sent: dict[str, Any] = {
        name: [None if np.isnan(value) else value for value in column]
        for name, column in columns.items()
        if name not in OF_THE_BODY or np.isfinite(getattr(line, name)).any()
    }
    if line.zones is not None:
        sent["zones"] = {"of": line.zones.of, "seconds": line.zones.seconds}
    return sent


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
    # What a device didn't measure isn't sent, nor by an app from before it was kept.
    names = [name for name in COLUMNS if name not in OF_THE_BODY or name in piece]
    zones = None
    if (told := piece.get("zones")) is not None:
        zones = Zones(str(told["of"]), tuple(float(each) for each in told["seconds"]))
    line = Line(*(np.array(piece.get(name, ()), np.float64) for name in COLUMNS), zones=zones)
    sizes = {len(getattr(line, name)) for name in names}
    if len(sizes) != 1 or len(line) < 2:
        raise ValueError("A line has the same number of each value")
    return line, TrackPart("", 0.0, line.start, line.end)
