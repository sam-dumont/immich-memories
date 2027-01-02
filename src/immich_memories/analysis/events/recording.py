"""Endpoint towns and local tie-breaks from the recording already matched to a cut."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.places.familiar import valid_coordinates
from immich_memories.analysis.places.geocoder import PlaceGeocoder, locality_of
from immich_memories.analysis.places.names import shown_city
from immich_memories.db import opened_store
from immich_memories.i18n import resolve_film_locale
from immich_memories.place_names import locality_name
from immich_memories.tracks.files import Place
from immich_memories.tracks.index import TrackIndex
from immich_memories.tracks.kept_lines import unpacked
from immich_memories.tracks.line import Line, metres_between
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.routes import ROUTES_FILE
from immich_memories.tracks.rules import EVENT_AROUND_S, EVENT_ENDS_M, OWN_REACH_M

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from immich_memories.api.models import Asset
    from immich_memories.config.loader import Config


@dataclass(frozen=True)
class Recording:
    sport: str
    local_start: datetime
    metres: float
    pictures: frozenset[str] = field(repr=False)
    line: Line | None = field(repr=False)
    places: tuple[tuple[str, Place], ...] = field(default=(), repr=False)

    def endpoints(self, assets: Sequence[Asset]) -> tuple[Asset, ...]:
        """Closest picture on each end's own clock and ground, in route order."""
        if self.line is None:
            return ()
        members = [a for a in assets if a.id in self.pictures]
        ends = (_near(members, self.line, i) for i in (0, -1))
        return tuple(a for a in ends if a is not None)


def _centres(assets: Sequence[Asset], places: Sequence[dict]) -> list[tuple[str, Place]]:
    """The cut saves Immich's town centres and the ids of the pictures that name each one."""
    names = {a.id: name for a in assets if (name := shown_city(a.exif_info))}
    centres = []
    for place in places:
        called = {names[key] for key in place["asset_ids"] if key in names}
        centre = place["latitude"], place["longitude"]
        if len(called) == 1 and valid_coordinates(*centre):
            centres.append((called.pop(), centre))
    return centres


def _places(
    line: Line, config: Config | None, centres: Sequence[tuple[str, Place]]
) -> tuple[tuple[str, Place], ...]:
    """The towns at the two fixes, without asking a geocoder for a missing cell."""
    cache = None
    if config and config.network.geocoding and (store := opened_store(config)):
        cache = PlaceGeocoder(store, resolve_film_locale(config.title_screens.locale), fetch=None)
    found = []
    for i in (0, -1):
        at = float(line.latitudes[i]), float(line.longitudes[i])
        if not valid_coordinates(*at):
            continue
        name = locality_name(locality_of(cache.address(*at))) if cache else None
        if not name and centres:
            distance, town = min((metres_between(*at, *centre), town) for town, centre in centres)
            if distance <= OWN_REACH_M:
                name = town
        if name:
            found.append((name, at))
    return tuple(found)


def _near(assets: Sequence[Asset], line: Line, index: int) -> Asset | None:
    def gap(a: Asset) -> float:
        return abs(a.local_taken_at.timestamp() - float(line.times[index]))

    for a in sorted(assets, key=gap):
        if gap(a) > min(EVENT_AROUND_S, line.seconds / 2):
            break
        exif = a.exif_info
        if exif is None or exif.latitude is None or exif.longitude is None:
            continue
        distance = metres_between(
            exif.latitude, exif.longitude, line.latitudes[index], line.longitudes[index]
        )
        if distance <= EVENT_ENDS_M:
            return a
    return None


def device_sport(sport: str) -> str:
    """Only explicit activities from the recording. A ride could be on horseback."""
    if sport in {"cycling", "running", "hiking", "walking", "skiing"}:
        return sport
    return {
        "e_biking": "cycling",
        "biking": "cycling",
        "bike": "cycling",
        "run": "running",
        "walk": "walking",
        "hike": "hiking",
        "alpine_skiing": "skiing",
        "alpine_ski": "skiing",
        "cross_country_skiing": "skiing",
    }.get(sport, "")


def _kept_line(index: TrackIndex | None, piece: dict) -> tuple[Line | None, str]:
    if index is None or not (archive := index.lines(piece["track_id"])):
        return None, ""
    for recorded in unpacked(archive) or ():
        line = recorded.line.shifted(piece["clock_difference"]).between(
            piece["start"], piece["end"]
        )
        if len(line) > 1:
            return line, device_sport(recorded.sport)
    return None, ""


def cut_recording(
    folder: Path | None, clips: Sequence[Any], config: Config, private: bool
) -> Recording | None:
    """Read the matched file from the store without scanning or fetching tracks."""
    if private or folder is None or not (folder / ROUTES_FILE).is_file():
        return None
    from immich_memories.db import open_store

    assets = [asset for clip in clips if (asset := getattr(clip, "asset", None))]
    return recording_for(folder, assets, TrackIndex(open_store(config)), config=config)


def recording_for(
    folder: Path | None,
    assets: Sequence[Asset],
    index: TrackIndex | None = None,
    *,
    config: Config | None = None,
) -> Recording | None:
    """One continuous recording witnessed by this group's own pictures, on their clock."""
    if folder is None:
        return None
    try:
        days = json.loads((folder / ROUTES_FILE).read_text())["days"]
        (day,) = days
        (piece,) = day["pieces"]
        if day["length_by"] not in (Source.LINE, Source.DEVICE):
            return None
        shown = {p["asset_id"] for p in day["pictures"]}
        first = next((a for a in assets if a.id in shown), None)
        if first is None:
            return None
        start = datetime.fromtimestamp(piece["start"], first.local_taken_at.tzinfo)
        if start.date() != first.local_taken_at.date():
            return None
        line, sport = _kept_line(index, piece)
        return Recording(
            sport,
            start.replace(tzinfo=None),
            float(day["metres"]),
            frozenset(shown),
            line,
            _places(line, config, _centres(assets, day.get("places", ())))
            if line is not None
            else (),
        )
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None
