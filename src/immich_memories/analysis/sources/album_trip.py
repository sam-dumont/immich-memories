"""Whether an album is one trip, by the rules that detect trips in the whole library.

An album filmed as a trip gets the trip's map, stops and chapters over the album's own
pictures. The measure is how much of the album the journey holds: a few pictures of packing
or coming home leave it a trip, a month of home life around a long weekend does not.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

from immich_memories.analysis.places.trip_detection import (
    DetectedTrip,
    Geocoder,
    detect_trips,
    haversine_km,
)
from immich_memories.analysis.places.trip_place import COVERING_SHARE

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.config.models.automation import TripsConfig

# First and last day of a journey.
Span = tuple[date, date]

# Two spans are one journey when they share this much of the longer one: phones on different
# clocks and an album that starts a day late agree, a weekend inside three weeks does not.
_SAME_JOURNEY_SHARE = 0.5


def album_trip(
    assets: Sequence[Asset], trips: TripsConfig, *, geocoder: Geocoder | None = None
) -> DetectedTrip | None:
    """The one trip an album is, named, or None when it is an album like any other.

    None without a home base, when the pictures hold no trip or several, and when the trip
    holds less than `COVERING_SHARE` of them. The geocoder is asked only once it is a trip.
    """
    if not is_one_trip(assets, trips):
        return None
    return _detected(assets, trips, geocoder=geocoder)[0]


def album_trip_span(assets: Sequence[Asset], trips: TripsConfig) -> Span | None:
    """The days of the one trip an album is, or None. Asks nobody for a name."""
    if not is_one_trip(assets, trips):
        return None
    (trip,) = _detected(assets, trips, name_locations=False)
    return trip.start_date, trip.end_date


def is_one_trip(assets: Sequence[Asset], trips: TripsConfig) -> bool:
    """Whether exactly one trip holds at least `COVERING_SHARE` of these pictures."""
    if not assets or trips.home is None:
        return False
    found = _detected(assets, trips, name_locations=False)
    if len(found) != 1:
        return False
    held = sum(_belongs(asset, found[0], trips) for asset in assets)
    return held / len(assets) >= COVERING_SHARE


def same_journey(one: Span, other: Span) -> bool:
    """Whether two journeys are the same one, told from two sets of pictures."""
    shared = (min(one[1], other[1]) - max(one[0], other[0])).days + 1
    longer = max((end - start).days + 1 for start, end in (one, other))
    return shared / longer >= _SAME_JOURNEY_SHARE


def _detected(
    assets: Sequence[Asset],
    trips: TripsConfig,
    *,
    name_locations: bool = True,
    geocoder: Geocoder | None = None,
) -> list[DetectedTrip]:
    return detect_trips(
        list(assets),
        trips.homebase_latitude,
        trips.homebase_longitude,
        min_distance_km=trips.min_distance_km,
        min_duration_days=trips.min_duration_days,
        max_gap_days=trips.max_gap_days,
        name_locations=name_locations,
        geocoder=geocoder,
    )


def _belongs(asset: Asset, trip: DetectedTrip, trips: TripsConfig) -> bool:
    """Taken on the trip's days, and not at home: a picture somebody sent has no position."""
    if not trip.start_date <= asset.local_taken_at.date() <= trip.end_date:
        return False
    exif = asset.exif_info
    if exif is None or exif.latitude is None or exif.longitude is None:
        return True
    home = (trips.homebase_latitude, trips.homebase_longitude)
    return haversine_km(*home, exif.latitude, exif.longitude) >= trips.min_distance_km
