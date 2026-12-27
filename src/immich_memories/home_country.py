"""The country a library lives in: where its home base is, as Immich's own geodata places it.

Holidays move by country, and the home base already says where home is. Immich answers where
a coordinate lies from the geodata it ships, so asking it stays inside the library's own server.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

logger = logging.getLogger(__name__)

# The holiday dates a library had before its home base said where it was.
_WITHOUT_A_HOME = "US"


def country_code(name: str | None) -> str | None:
    """The ISO 3166 code of a country as Immich names it, or None when the name is unknown.

    CLDR recognises display names and Immich's official names; the holidays registry
    also recognises forms such as "The Netherlands".
    """
    if not name:
        return None
    from immich_memories.i18n_places import country_code as place_country_code

    if code := place_country_code(name):
        return code
    from holidays.registry import COUNTRIES

    key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_").removeprefix("the_")
    entry = COUNTRIES.get(key)
    return entry[1] if entry else None


def home_country(config: Config) -> str:
    """The ISO code of the country the home base is in, or the US when there is no home base
    or Immich cannot say."""
    return known_home_country(config) or _WITHOUT_A_HOME


def known_home_country(config: Config) -> str | None:
    """The verified home country, with no holiday-calendar default for an unknown home."""
    trips = config.trips
    if trips.homebase_latitude == trips.homebase_longitude == 0.0:
        return None
    from immich_memories.security import credential_fingerprint

    # WHY: the cache key carries a fingerprint, never the key itself, so no repr of the
    # cache ever prints the credential; the uncached fetch below holds the real key only
    # for the span of one request.
    key = (
        config.immich.url,
        credential_fingerprint(config.immich.api_key),
        trips.homebase_latitude,
        trips.homebase_longitude,
    )
    if key not in _country_cache:
        cached = _fetch_country(config.immich.url, config.immich.api_key, *key[2:])
        if len(_country_cache) >= _COUNTRY_CACHE_MAX:
            _country_cache.clear()
        _country_cache[key] = cached
    return _country_cache[key]


_country_cache: dict[tuple[str, str, float, float], str | None] = {}
_COUNTRY_CACHE_MAX = 8


def home_town(config: Config) -> str | None:
    """The town the home base is in as Immich names it on pictures, or None when it can't say."""
    trips = config.trips
    if trips.homebase_latitude == trips.homebase_longitude == 0.0:
        return None
    immich = config.immich
    place = _fetch_place(
        immich.url, immich.api_key, trips.homebase_latitude, trips.homebase_longitude
    )
    return (place or {}).get("city") or None


def _fetch_country(url: str, api_key: str, lat: float, lon: float) -> str | None:
    place = _fetch_place(url, api_key, lat, lon)
    if place is None:
        return None
    name = place.get("country")
    code = country_code(name)
    if code is None:
        logger.warning("Home country not recognised: %r", name)
    return code


def _fetch_place(url: str, api_key: str, lat: float, lon: float) -> dict | None:
    """Immich's city, state and country at a point; None when it could not be asked."""
    try:
        response = httpx.get(
            f"{url.rstrip('/')}/api/map/reverse-geocode",
            params={"lat": lat, "lon": lon},
            headers={"x-api-key": api_key},
            timeout=10.0,
        )
        response.raise_for_status()
        rows = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Immich could not say where the home base is (%s)", exc)
        return None
    first = rows[0] if isinstance(rows, list) and rows else {}
    return first if isinstance(first, dict) else {}
