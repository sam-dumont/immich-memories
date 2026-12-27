"""Administrative place names from Nominatim, asked once per place and kept in the store.

Immich names every picture after the nearest GeoNames town of 500 people or more, so a
district that is not a municipality of its own (Wilrijk, inside Antwerp) is named after
whichever neighbour's point is closest (Hoboken, Edegem). OpenStreetMap carries the parent city.

This is opt-in (`network.geocoding`): with it off nothing here is built and no coordinate
leaves the host. With it on, each coordinate is rounded to two decimals (about a kilometre)
before it is sent, and the answer is kept per rounded cell and language in the store, so a
library is asked about once, not once per render. Nominatim's usage policy is one request a
second with an identifying User-Agent; a self-hosted Nominatim takes the same requests.
Anything that fails leaves Immich's own name in place: a film is never held up by a geocoder.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import sqlalchemy as sa

from immich_memories._version import __version__
from immich_memories.analysis.places.scope import SETTLEMENT_KEYS
from immich_memories.config.models.network import GEOCODING_HOST
from immich_memories.db import Store, now_db
from immich_memories.db.tables import geocoded_places
from immich_memories.db.upsert import upsert
from immich_memories.place_names import in_film_script, one_script_name
from immich_memories.tracking.report_context import private_place_name

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

logger = logging.getLogger(__name__)

Address = dict[str, str]
Fetch = Callable[[float, float], "Address | None"]

# About 1.1 km at the equator: nearby pictures share a question; no exact GPS is sent.
_PRECISION = 2
# Zoom 14 selects settlement nodes: in Laeken it returns nearby Mutsaard. Street-level
# lookup carries the containing suburb instead. We still send rounded GPS and keep only
# administrative names, never the street itself.
_DISTRICT_ZOOM = 16
# What is kept of an answer. Anything finer (road, house number, postcode) is dropped.
_ADMINISTRATIVE = frozenset(
    {
        "quarter",
        "suburb",
        "city_district",
        "borough",
        "hamlet",
        "village",
        "town",
        "city",
        "municipality",
        "island",
        "state_district",
        "state",
        "province",
        "county",
        "country",
        "country_code",
    }
)
# A municipality comes last: in some countries that key is a whole district of towns, named
# after a place tens of kilometres away.
_LOCALITY_KEYS = (*SETTLEMENT_KEYS, "hamlet", "municipality")
_DISTRICT_KEYS = ("suburb", "city_district", "borough")
# The Las Vegas Strip lies in two towns of their own, and nothing in their address says so.
_KNOWN_AS = {
    ("us", "Clark County", "Paradise"): "Las Vegas",
    ("us", "Clark County", "Winchester"): "Las Vegas",
}
_USER_AGENT = f"immich-memories/{__version__} (+https://github.com/sam-dumont/immich-memories)"


def cell_of(latitude: float, longitude: float) -> tuple[float, float]:
    """The rounded coordinate that is sent and cached in place of the picture's own."""
    return round(latitude, _PRECISION), round(longitude, _PRECISION)


@private_place_name
def locality_of(address: Address) -> str | None:
    """The city, town or village an address is in; None when only finer labels are known."""
    return _first(address, _LOCALITY_KEYS)


def town_both_name(address: Address, known: str | None) -> str | None:
    """The town of a village or hamlet, when Immich and the map's own municipality agree on it.

    Either alone is wrong too often: Immich names the nearest point of its list, often the next
    village, and a municipality can be named after a place tens of kilometres away.
    """
    in_a_town = any(address.get(key) for key in ("city", "town"))
    in_a_village = any(address.get(key) for key in ("village", "hamlet"))
    agreed = known is not None and address.get("municipality", "").casefold() == known.casefold()
    return known if in_a_village and not in_a_town and agreed else None


def district_of(address: Address) -> str | None:
    """The part of a city an address is in, whichever of OpenStreetMap's keys holds it."""
    return _first(address, _DISTRICT_KEYS)


def _first(address: Address, keys: tuple[str, ...]) -> str | None:
    return next((address[key] for key in keys if address.get(key)), None)


def place_geocoder_for(config: Config) -> PlaceGeocoder | None:
    """The geocoder this configuration allows, or None: `network.geocoding` is off by default.

    It answers in the film's caption language, the one every place name on screen is in.

    Returning None rather than a geocoder that answers nothing keeps the outside call out of
    the code path instead of inside a branch of it.
    """
    if not config.network.geocoding:
        return None
    from immich_memories.db import open_store
    from immich_memories.i18n import resolve_film_locale

    language = resolve_film_locale(config.title_screens.locale)
    fetch = nominatim_fetch(language, config.network.geocoding_url)
    return PlaceGeocoder(open_store(config), language, fetch)


def accept_language_chain(language: str) -> str:
    """Nominatim's `accept-language` value: the film's language, then its base language.

    No "en" is appended (#1954): a place with no translation in either must keep its
    own native name, never English boilerplate ("Municipality of Platanias" in a
    French film). Nominatim already falls back to its own `name` tag on its own once
    nothing in the requested list is available -- that fallback is not a header this
    code sends, it is what happens when the sent list runs out.
    """
    return ",".join(dict.fromkeys((language, language.split("-")[0])))


def nominatim_fetch(language: str, url: str = "") -> Fetch:
    """The rate-limited reverse geocoder, answering in `language`.

    `url` is a self-hosted Nominatim (`http://nominatim.lan:8080`); empty means the public
    OpenStreetMap service. Built only once the caller has decided geocoding is allowed.
    """
    from geopy.extra.rate_limiter import RateLimiter
    from geopy.geocoders import Nominatim

    parts = urlsplit(url.strip()) if url.strip() else None
    domain = f"{parts.netloc}{parts.path}".rstrip("/") if parts else GEOCODING_HOST
    scheme = parts.scheme if parts and parts.scheme else "https"
    geolocator = Nominatim(user_agent=_USER_AGENT, domain=domain, scheme=scheme, timeout=10)
    # Let PlaceGeocoder distinguish outages from genuine empty answers. The limiter's
    # default swallows errors as None, which otherwise poisons the persistent cache.
    reverse = RateLimiter(
        geolocator.reverse, min_delay_seconds=1, max_retries=0, swallow_exceptions=False
    )

    def fetch(latitude: float, longitude: float) -> Address | None:
        languages = accept_language_chain(language)
        location = reverse(f"{latitude}, {longitude}", zoom=_DISTRICT_ZOOM, language=languages)
        if location is None:
            return None
        address = location.raw.get("address", {})
        return {
            key: value
            for key, value in address.items()
            if key in _ADMINISTRATIVE and isinstance(value, str)
        }

    return fetch


class PlaceGeocoder:
    """Administrative names around a coordinate, by rounded cell and language.

    `fetch` is the one outside call. An answer, including "nothing here", is written to the
    store as soon as it arrives; an error is not, and stops this instance asking, so an
    outage costs one failed call rather than one per place.
    """

    def __init__(self, store: Store, language: str, fetch: Fetch) -> None:
        self._store = store
        self._language = language
        self._fetch: Fetch | None = fetch
        # Many pictures share one rounded cell: the store is asked once per cell and run.
        self._answered: dict[str, Address] = {}

    def address(self, latitude: float, longitude: float) -> Address:
        """The names around this point, `{}` when nobody can say."""
        latitude, longitude = cell_of(latitude, longitude)
        # Old zoom/language-policy answers must not mask the corrected query. The "en"
        # cache key from #1947 is deliberately abandoned, not renamed: those cells cached
        # an English fallback answer that #1954 removed, and must be asked again rather
        # than reused, with the film's own accept-language chain (never "en").
        cell = f"z{_DISTRICT_ZOOM}-film:{latitude:.{_PRECISION}f},{longitude:.{_PRECISION}f}"
        if cell in self._answered:
            return self._answered[cell].copy()
        with self._store.connect() as connection:
            known = connection.execute(
                sa.select(geocoded_places.c.address).where(
                    geocoded_places.c.cell == cell,
                    geocoded_places.c.language == self._language,
                )
            ).scalar_one_or_none()
        if known is not None:
            self._answered[cell] = _in_one_script(dict(known), self._language)
            return self._answered[cell].copy()
        if self._fetch is None:
            return {}
        try:
            answer = self._fetch(latitude, longitude) or {}
        except Exception as error:  # noqa: BLE001
            # WHY so broad: geopy raises its own hierarchy, and only part of it inherits from
            # OSError. A geocoder that is down, rate limiting or refusing must cost the film
            # its better names, never the film.
            logger.info("Reverse geocoding unavailable (%s); keeping Immich's names", error)
            self._fetch = None
            return {}
        with self._store.begin() as connection:
            upsert(
                connection,
                geocoded_places,
                [
                    {
                        "cell": cell,
                        "language": self._language,
                        "address": answer,
                        "fetched_at": now_db(),
                    }
                ],
                ("cell", "language"),
            )
        self._answered[cell] = _in_one_script(answer, self._language)
        return self._answered[cell].copy()


def _in_one_script(address: Address, language: str) -> Address:
    """Every name in one script, the film's where the name has it (#2637).

    Done on the way out rather than before the store, so an answer cached before
    this rule reads as cleanly as a fresh one and the store keeps what Nominatim said.
    A name with nothing left in it is dropped, so the caller keeps Immich's own name.
    """
    cleaned = {
        key: one_script_name(value, language) if isinstance(value, str) else None
        for key, value in address.items()
    }
    names = {key: value for key, value in cleaned.items() if value}
    if town := _KNOWN_AS.get(
        (names.get("country_code", ""), names.get("county", ""), names.get("town", ""))
    ):
        names["town"] = town
    return names | _readable_town(names, language)


def _readable_town(address: Address, language: str) -> Address:
    """The district's name for a town only the locals can read, when the district has one.

    OpenStreetMap translates some districts and not their town: "Kalamaria (quarter)" in
    "Καλαμαριά". A film in French shows the name its viewers can read.
    """
    key = next((key for key in _LOCALITY_KEYS if address.get(key)), None)
    district = district_of(address)
    if key is None or district is None or in_film_script(address[key], language):
        return {}
    return {key: district} if in_film_script(district, language) else {}
