"""The opening map of a recorded trip: the flight, long enough to read the title. Then the point
goes all the way, and at the end everything stands still. It always takes that long; a film too
short for it opens with the flight to the first place.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple

from immich_memories.processing.timeline_preview import film_sequence
from immich_memories.titles.map_hops import named_stops

if TYPE_CHECKING:
    from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings

__all__ = ["TripOpening", "trip_opening"]

# Seconds: until the camera has landed on all of the trip, until the point has arrived, and at the
# end with nothing moving. The point sets off just before the camera lands.
_LANDS_IN, _GOES_ON, _STANDS = 6.6, 6.6, 2.8
# More names than this can't be read in passing.
_MOST_NAMES = 5
# The most of a film all of its maps may take together.
_MAPS_SHARE = 0.25


class TripOpening(NamedTuple):
    """Which stops an opening names, the seconds it lasts, those the point still travels for once
    the camera has landed, and those everything stands still for."""

    named: tuple[int, ...]
    seconds: float = _LANDS_IN + _GOES_ON + _STANDS
    travels: float = _GOES_ON
    stands: float = _STANDS


def trip_opening(clips: Sequence[AssemblyClip], titles: TitleScreenSettings) -> TripOpening | None:
    """The opening on the whole way of a trip that was recorded as a journey; None for any other,
    which flies to its first place, and in a film too short to show a way calmly."""
    stops, recorded = titles.trip_locations or [], titles.trip_way
    if len(stops) < 2 or not titles.map_tiles or recorded is None or not recorded.is_the_trip:
        return None
    sequence = film_sequence(list(clips), titles)
    cards = sum(clip.duration for clip in sequence if clip.asset_id.startswith("location_"))
    shots = sum(clip.duration for clip in sequence if not clip.is_title_screen)
    opening = TripOpening(tuple(named_stops(stops, min(_MOST_NAMES, len(stops)))))
    room = shots * _MAPS_SHARE / (1 - _MAPS_SHARE) - cards
    return opening if opening.seconds <= room else None
