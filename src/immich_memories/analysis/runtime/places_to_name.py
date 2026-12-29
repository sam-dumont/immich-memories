"""The pictures of a period whose place name a film can come to read.

A film of one person reads a few hundred pictures out of a year of thousands, and every place
name is a question to a service that takes one a second. Its own pictures need one, and two
groups around them do as well: the pictures of the same event, which are read together with
them, and those of the same trip, which is named from all its pictures. Both are found from
times and coordinates, so no name is needed to know which names are.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from immich_memories.analysis.audience.exposure_chains import runs_holding
from immich_memories.analysis.corpus.moment_grouping import EPISODE_WINDOW_MINUTES
from immich_memories.analysis.places.home_radius import home_of
from immich_memories.analysis.places.trip_detection import detect_trips
from immich_memories.api.models import Asset, VideoClipInfo, asset_of

if TYPE_CHECKING:
    from immich_memories.config.models.automation import TripsConfig

Source = Asset | VideoClipInfo


def pictures_to_name(
    film: Sequence[Source], others: Sequence[Source], trips: TripsConfig
) -> list[Asset]:
    """The film's own pictures, with those of `others` in one of their events or trips.

    An event is every picture no further than the episode window from the next one, wherever it
    was taken: the episodes the reader is given are always inside one.
    """
    own = [asset_of(source) for source in film]
    if not others:
        return own
    pool = [*own, *(asset_of(source) for source in others)]
    wanted = runs_holding(
        ((asset.id, asset.file_created_at) for asset in pool),
        {asset.id for asset in own},
        window_seconds=EPISODE_WINDOW_MINUTES * 60,
    )
    for trip in _trips(pool, trips):
        if not wanted.isdisjoint(trip):
            wanted |= trip
    return [asset for asset in pool if asset.id in wanted]


def _trips(pool: list[Asset], trips: TripsConfig) -> list[set[str]]:
    home = home_of(trips)
    if home is None:
        return []
    found = detect_trips(
        pool,
        *home,
        trips.min_distance_km,
        trips.min_duration_days,
        trips.max_gap_days,
        name_locations=False,
    )
    return [set(trip.asset_ids) for trip in found]
