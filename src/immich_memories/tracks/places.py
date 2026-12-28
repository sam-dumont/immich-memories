"""Where the places are that a day's pictures name, by Immich's own list of towns and villages.

A picture carries the name of the place nearest to it, and that can be kilometres away: the first
picture with a name says where its area begins, never where the place is.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import httpx

from immich_memories.analysis.places.names import shown_city
from immich_memories.api.immich import ImmichAPIError
from immich_memories.tracks.line import metres_between
from immich_memories.tracks.routes import RouteDay, RoutePlace

if TYPE_CHECKING:
    from immich_memories.api.models import Asset, Place
    from immich_memories.api.sync_client import SyncImmichClient

__all__ = ["with_places"]

logger = logging.getLogger(__name__)

_Spot = tuple[float, float]


def with_places(day: RouteDay, assets: Iterable[Asset], client: SyncImmichClient) -> RouteDay:
    """The day with the places its pictures name, each asked for once. None at all when Immich
    doesn't answer: a map without a name is better than one with a wrong one."""
    on_the_day = {picture.asset_id for picture in (*day.pictures, *day.others)}
    named: dict[str, dict[str, _Spot]] = {}
    for asset in assets:
        exif = asset.exif_info
        if asset.id not in on_the_day or exif is None or not (name := shown_city(exif)):
            continue
        if exif.latitude is not None and exif.longitude is not None:
            named.setdefault(name, {})[asset.id] = (exif.latitude, exif.longitude)
    places = []
    try:
        for name, taken in sorted(named.items()):
            called = [place for place in client.search_places(name) if place.name == name]
            if (place := _the_one(called, list(taken.values()))) is not None:
                places.append(RoutePlace(place.latitude, place.longitude, tuple(sorted(taken))))
    except (ImmichAPIError, httpx.HTTPError, OSError) as error:
        logger.warning(
            "Immich did not say where the places on the way are, so the route map names none: %s",
            type(error).__name__,
        )
        return day
    return replace(day, places=tuple(places))


def _the_one(called: Sequence[Place], taken: Sequence[_Spot]) -> Place | None:
    """Of several places with one name the one nearest to every picture that carries it; None
    when the pictures don't agree on one."""
    nearest = {
        min(range(len(called)), key=lambda n: _metres(called[n], spot)) for spot in taken if called
    }
    return called[nearest.pop()] if len(nearest) == 1 else None


def _metres(place: Place, spot: _Spot) -> float:
    return float(metres_between(place.latitude, place.longitude, *spot))
