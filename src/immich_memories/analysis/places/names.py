"""One place name for every surface that shows one (#1591).

Immich names a picture after the nearest GeoNames town, which can be a city district.
With `network.geocoding` on, OpenStreetMap's district near home, or its city, town or village away
from home (the village's town when Immich and the map agree on one), replaces it wherever a viewer
reads a place: story titles and the moment wall, location cards and map stops, captions, the saved
storyboard and the report. Code that matches or groups places (a request for a city, a day that
changes town, the usual cities) keeps Immich's `city`, which is what Immich's search answers in.

Names are resolved once, where a film's pictures arrive, through the store-cached geocoder
(one question per 1 km cell and language), and travel on the picture as `ExifInfo.place_name`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from immich_memories.analysis.places.familiar import valid_coordinates
from immich_memories.analysis.places.geocoder import (
    district_of,
    locality_of,
    place_geocoder_for,
    town_both_name,
)
from immich_memories.analysis.places.home_radius import home_of, near_home_of
from immich_memories.api.models import asset_of
from immich_memories.i18n_places import country_code
from immich_memories.place_names import degraded_locality_name, locality_name

if TYPE_CHECKING:
    from immich_memories.analysis.places.geocoder import Address, PlaceGeocoder
    from immich_memories.api.models import Asset, ExifInfo, VideoClipInfo
    from immich_memories.config.loader import Config


class PlaceNames:
    """The district near home, the town away from it, when the geocoder knows one."""

    def __init__(
        self, geocoder: PlaceGeocoder | None, home: tuple[float, float] | None = None
    ) -> None:
        self._geocoder = geocoder
        self._home = home

    def _address(
        self, latitude: float | None, longitude: float | None, country: str | None
    ) -> Address:
        if self._geocoder is None or not valid_coordinates(latitude, longitude):
            return {}
        assert latitude is not None and longitude is not None
        address = self._geocoder.address(latitude, longitude)
        expected = country_code(country or "")
        found = address.get("country_code", "").upper()
        # A rounded cell can cross a border. Never make "Chamonix, Italy" by combining
        # one geocoder's city with the other's country; retain the source for review.
        return {} if expected and found and expected != found else address

    def _locality(
        self,
        address: Address,
        latitude: float | None,
        longitude: float | None,
        known_name: str | None,
    ) -> str | None:
        if (
            latitude is not None
            and longitude is not None
            and near_home_of(self._home, [(latitude, longitude)])
        ):
            return district_of(address) or locality_of(address)
        return town_both_name(address, known_name) or locality_of(address)

    def localities_at(
        self,
        points: Iterable[tuple[float | None, float | None, str | None]],
        *,
        known_names: Iterable[str | None] | None = None,
    ) -> list[str | None]:
        """The name a viewer reads at each point: the district near home, the town elsewhere.

        A district is where someone lives; to a visitor it is a name nobody told them. So a
        week in one suburb of London is a week in London. Quarters, streets and POIs
        never become labels.

        `known_names` (index-aligned with `points`) is a name already known for that
        point without the geocoder -- Immich's own city, typically. It wins over a
        geocoder answer that names nothing at this scale (an inflected admin phrase);
        when neither has a nominative name, that admin phrase is used anyway, un-inflected
        where possible, rather than showing nothing at all (#1954 follow-up).
        """
        positioned = list(points)
        if self._geocoder is not None:
            self._geocoder.look_up(
                (lat, lon)
                for lat, lon, _ in positioned
                if lat is not None and lon is not None and valid_coordinates(lat, lon)
            )
        known: list[str | None] = (
            [None] * len(positioned) if known_names is None else list(known_names)
        )
        labels = [
            self._locality(self._address(lat, lon, country), lat, lon, known_name)
            for (lat, lon, country), known_name in zip(positioned, known, strict=True)
        ]
        return [
            locality_name(label) or known_name or degraded_locality_name(label)
            for label, known_name in zip(labels, known, strict=True)
        ]

    def name(self, sources: Iterable[Asset | VideoClipInfo]) -> None:
        """Give every positioned picture the place a viewer will be shown, once."""
        if self._geocoder is None:
            return
        positioned = [
            exif
            for source in sources
            if (exif := asset_of(source).exif_info) is not None
            and exif.latitude is not None
            and exif.longitude is not None
        ]
        labels = self.localities_at(
            ((e.latitude, e.longitude, e.country) for e in positioned),
            known_names=(e.city for e in positioned),
        )
        for exif, label in zip(positioned, labels, strict=True):
            exif.place_name = label


def place_names_for(config: Config) -> PlaceNames:
    """The resolver this configuration allows: it asks nobody while `network.geocoding` is off."""
    return PlaceNames(place_geocoder_for(config), home_of(config.trips))


def shown_city(exif: ExifInfo | None) -> str | None:
    """The city a viewer reads for a picture: its resolved locality, else Immich's name."""
    if exif is None:
        return None
    return exif.place_name or exif.city
