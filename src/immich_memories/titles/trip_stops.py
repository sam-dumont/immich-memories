"""The stops a trip intro flies to: every one named, close ones named once.

A hike through seven villages is one area of stay, not seven destinations. Stops
are grouped with the trip-leg rule (points that stay within `CITY_SPREAD_KM` of
each other). A group of three or more becomes one stop at its middle, named by
the place its members share in the geocoder's answer (in the film's language);
without a shared level it is named "first → last". A group of one or two keeps
each town's own name. A stop nobody can name is dropped: an unlabelled dot on a
map tells the viewer nothing.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import starmap
from operator import itemgetter
from typing import NamedTuple

from immich_memories.analysis.places.scope import place_groups, shared_place_name
from immich_memories.analysis.places.trip_detection import haversine_km
from immich_memories.place_names import degraded_locality_name, locality_name

AddressOf = Callable[[float, float], Mapping[str, str]]

# A cluster's shared name, locality first, then the municipality villages merged into,
# then the county, district, island and region. Never the country: it names the whole trip.
_SHARED_KEYS = (
    "city",
    "town",
    "village",
    "municipality",
    "county",
    "state_district",
    "island",
    "province",
    "state",
)
# Fewer than this many close stops keep their own names; a map shows two labels fine.
_AGGREGATE_FROM = 3


@dataclass(frozen=True)
class TripStop:
    """One place the intro shows, with the name its pin carries."""

    lat: float
    lon: float
    name: str


def _shared_names(
    members: list[tuple[float, float]], address_of: AddressOf | None
) -> tuple[str | None, str | None]:
    """(nominative, degraded) shared name for a cluster, or (None, None) with no geocoder.

    The geocoder's raw answer carries administrative wording ("Municipality of
    Platanias", "Δήμος Πλατανιά"); the pin reads the town the same way every other
    locality does. The degraded form un-inflects the admin word anyway ("Πλατανιά")
    for when nothing else -- not even the cluster's own member names -- can name it
    (#1954 follow-up): a slightly-off name beats no name.
    """
    if address_of is None:
        return None, None
    addresses = list(starmap(address_of, members))
    name = shared_place_name(addresses, _SHARED_KEYS)
    return locality_name(name), degraded_locality_name(name)


def _fallback_name(names: list[str]) -> str | None:
    distinct = list(dict.fromkeys(name for name in names if name))
    if not distinct:
        return None
    return distinct[0] if len(distinct) == 1 else f"{distinct[0]} → {distinct[-1]}"


def map_name(label: str) -> str:
    """What a stop on the way is called: "Annecy, France" is Annecy, and leaves room for others."""
    place = label.rpartition(", ")[0] or label
    return locality_name(place) or degraded_locality_name(place) or place


class Stay(NamedTuple):
    """What the film's shots say of a stop: when the trip first got there, how long it was there
    in all, nights included, and how many shots are from it."""

    since: float = math.inf
    seconds: float = 0.0
    shots: int = 0


def stays(
    stops: Sequence[tuple[float, float]], shots: Iterable[tuple[float, float, float]]
) -> list[Stay]:
    """How long the trip was at each of its stops, from the place and the time of every shot: it
    stays where a shot was taken until the next one."""
    found = [Stay()] * len(stops)
    if not found:
        return found
    in_order = sorted(shots, key=itemgetter(2))
    for (lat, lon, at), (_, _, until) in zip(
        in_order, [*in_order[1:], *in_order[-1:]], strict=True
    ):
        stop = min(range(len(stops)), key=lambda one: haversine_km(lat, lon, *stops[one]))
        stay = found[stop]
        found[stop] = Stay(min(stay.since, at), stay.seconds + until - at, stay.shots + 1)
    return found


def group_trip_stops(
    locations: list[tuple[float, float]],
    names: list[str],
    address_of: AddressOf | None = None,
) -> list[TripStop]:
    """The intro's stops, in the order the trip first reaches them.

    `names` is index-aligned with `locations` ("" where unknown). `address_of` is the
    geocoder's administrative answer for a point; it is asked only about members of a
    group large enough to share one name.
    """
    stops: list[TripStop] = []
    for group in place_groups(locations):
        members = [locations[i] for i in group]
        member_names = [names[i] if i < len(names) else "" for i in group]
        if len(group) < _AGGREGATE_FROM:
            stops.extend(
                TripStop(lat, lon, name)
                for (lat, lon), name in zip(members, member_names, strict=True)
                if name
            )
            continue
        nominative, degraded = _shared_names(members, address_of)
        name = nominative or _fallback_name(member_names) or degraded
        if name:
            lat = sum(lat for lat, _ in members) / len(members)
            lon = sum(lon for _, lon in members) / len(members)
            stops.append(TripStop(lat, lon, name))
    return stops
