"""The outside hosts a run may contact, none of them by default.

A default run reaches the user's Immich server, the endpoints the user wrote
down themselves, and nothing else. Each switch here buys back one third-party
host, and every one of them learns something about where the pictures were
taken.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from immich_memories.config.models.resources import http_url_or_blank

# Named here so the docs, the preflight rows and the code cannot drift apart.
GEOCODING_HOST = "nominatim.openstreetmap.org"
MAP_TILE_HOST = "server.arcgisonline.com"
EVENT_SEARCH_HOST = "html.duckduckgo.com"
# The ground under a map: its heights, then what grows there, and for a route its picture.
GROUND_HEIGHTS_HOST = "s3.amazonaws.com"
GROUND_LAND_HOSTS = (
    "esa-worldcover.s3.eu-central-1.amazonaws.com",
    "esa-worldcover-s2.s3.eu-central-1.amazonaws.com",
)


class NetworkConfig(BaseModel):
    """Third-party hosts this install is allowed to reach."""

    geocoding: bool = Field(
        default=False,
        description=(
            f"Reverse geocode through {GEOCODING_HOST}: city and village names where "
            "Immich names a district or neighbouring town, on every name shown, better trip names, and "
            "place names in the film's language. Sends each trip centroid and the coordinates "
            "of the pictures in the film's window, rounded to about a kilometre, once per place"
        ),
    )
    geocoding_url: str = Field(
        default="",
        description=(
            "A self-hosted Nominatim to ask instead of the public one "
            "(e.g. http://nominatim.lan:8080). Only read when geocoding is on"
        ),
    )
    map_tiles: bool = Field(
        default=False,
        description=(
            f"Fetch satellite tiles from {MAP_TILE_HOST}: the trip fly-over, the static "
            "trip map and the map moves between places. Sends tile coordinates covering "
            "the trip area and the home base. The ground under those maps comes from "
            f"{GROUND_HEIGHTS_HOST} (heights) and {GROUND_LAND_HOSTS[0]} (woods, snow and water). "
            "The map of a route you uploaded takes all of these, and the ground's brightness from "
            f"{GROUND_LAND_HOSTS[1]}; off, it is drawn on plain paper. "
            "Asked for by whole tiles, never by a position"
        ),
    )

    event_search: Literal["off", "duckduckgo"] = Field(
        default="off",
        description=(
            "Where to look up which race, festival or fair a one-day film shows, when the signs in "
            f"its pictures don't settle it. duckduckgo asks {EVENT_SEARCH_HOST}, without a key: "
            "that site asks programs not to use this page, its terms are unclear and it can stop "
            "working. Sends the date, up to two start or finish towns away from home and "
            "the sport or kind of event, then reads up to four public "
            "pages. Never sends your home town. Sends a neighbouring town within about 3 km "
            "only when the pictures show an event. Needs a home base. A language model is optional"
        ),
    )

    overpass_url: str = Field(
        default="",
        description=(
            "An OpenStreetMap (Overpass) server that knows the surface of roads and paths "
            "(e.g. http://overpass.lan/api/interpreter), for the map of a route you uploaded. "
            "Only read when map_tiles is on. Sends which squares of a tenth of a degree the "
            "route passes, never the route. Empty: no server is asked"
        ),
    )

    overpass_fallback_url: str = Field(
        default="",
        description=(
            "A second OpenStreetMap (Overpass) server to ask once if the first fails. "
            "Only read when map_tiles is on and overpass_url is set. Sends the same whole "
            "squares of a tenth of a degree, never the route. Empty: no second server"
        ),
    )

    _http_url = field_validator("geocoding_url", "overpass_url", "overpass_fallback_url")(
        http_url_or_blank
    )
