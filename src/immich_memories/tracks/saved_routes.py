"""Reads `tracks.private.json` back into routes, the geometry from the track files themselves."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from immich_memories.tracks.events import Event, EventEvidence, EventShot
from immich_memories.tracks.files import Listing, TrackFile
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.outings import Special
from immich_memories.tracks.pictures import Confidence, PlacedBy, RoutePicture, When
from immich_memories.tracks.power import power_for_map
from immich_memories.tracks.reading import TrackUnreadable
from immich_memories.tracks.routes import (
    ROUTES_FILE,
    FilmRoutes,
    Role,
    RouteDay,
    RoutePiece,
    RoutePlace,
    TrackPart,
)
from immich_memories.tracks.rules import SportFamily


def load_film_routes(folder: Path, library: TrackLibrary) -> FilmRoutes:
    """The routes saved beside a cut, read again from the files that are still there."""
    try:
        saved = json.loads((folder / ROUTES_FILE).read_text())
        role = Role(saved["role"])
        days = [(day, [TrackPart(**part) for part in day["pieces"]]) for day in saved["days"]]
        lines = _lines_of(library, {part.track_id for _, parts in days for part in parts})
        rebuilt = [
            day_from_record(day, kept) for day, parts in days if (kept := _rebuilt(parts, lines))
        ]
    # WHY: a film without its routes is the film it was before there were any.
    except (OSError, ValueError, KeyError, TypeError):
        return FilmRoutes()
    if not rebuilt:
        return FilmRoutes()
    # A cut of before didn't say.
    return FilmRoutes(role, tuple(rebuilt), one_event=saved.get("one_event") is True)


def _sport(name: str) -> SportFamily:
    try:
        return SportFamily(name)
    except ValueError:
        return SportFamily.OTHER


def day_from_record(day: dict[str, Any], lines: Sequence[tuple[Line, TrackPart]]) -> RouteDay:
    """What `day_record` wrote, on the lines of it that are still there."""
    when = date.fromisoformat(day["day"])
    event = day["event"]
    # A total holds for all of the day, not for what is left of it.
    whole = len(lines) == len(day["pieces"])
    return RouteDay(
        day=when,
        pieces=tuple(RoutePiece(when, line, part) for line, part in lines),
        # A cut of before may name a way to move that is told in the general way now.
        sport=_sport(day["sport"]),
        metres=day["metres"],
        climb=day["climb"] if whole else None,
        length_by=Source(day["length_by"]) if whole else Source.DOUBTFUL,
        timer=day["timer"] if whole else None,
        days=tuple(date.fromisoformat(each) for each in day["days"]),
        special=tuple(Special(name) for name in day["special"]),
        event=_event_from_json(event) if event else None,
        event_checked=day["event_checked"],
        pictures_taken=day["pictures_taken"],
        most_of_its_day=day.get("most_of_its_day", False),
        pictures=tuple(_picture_from_json(picture) for picture in day["pictures"]),
        others=tuple(_picture_from_json(picture) for picture in day["others"]),
        # A cut from before places were kept has none.
        places=tuple(
            RoutePlace(place["latitude"], place["longitude"], tuple(place["asset_ids"]))
            for place in day.get("places", ())
        ),
    )


def _event_from_json(saved: dict[str, Any]) -> Event:
    # Cuts of before also hold the name of a distance.
    return Event(EventEvidence(saved["evidence"]))


def _picture_from_json(saved: dict[str, Any]) -> RoutePicture:
    typed: dict[str, Any] = {
        "when": When(saved["when"]),
        "confidence": Confidence(saved["confidence"]),
        "placed_by": PlacedBy(saved["placed_by"]),
        "shows": EventShot(saved["shows"]) if saved["shows"] else None,
    }
    return RoutePicture(**(saved | typed))


def _lines_of(library: TrackLibrary, wanted: set[str]) -> dict[str, list[Line]]:
    listing = library.refresh() if wanted else Listing()
    files = {t.id: t for t in (*listing.duplicates, *listing.tracks) if t.id in wanted}
    return {track_id: _lines_in(library, file) for track_id, file in files.items()}


def _lines_in(library: TrackLibrary, file: TrackFile) -> list[Line]:
    try:
        return [
            power_for_map(recording.line, recording.sport, recording.detail)
            for recording in library.recordings(file)
        ]
    except TrackUnreadable:
        return []


def _rebuilt(
    parts: Iterable[TrackPart], lines: dict[str, list[Line]]
) -> list[tuple[Line, TrackPart]]:
    """The pieces whose file is still there, each from the one recording it was cut from."""
    rebuilt = []
    for part in parts:
        cut = (
            line.shifted(part.clock_difference).between(part.start, part.end)
            for line in lines.get(part.track_id, ())
        )
        if (line := next((line for line in cut if len(line) > 1), None)) is not None:
            rebuilt.append((line, part))
    return rebuilt
