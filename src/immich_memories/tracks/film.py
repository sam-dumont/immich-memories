"""Find a film's tracks while it is being made, and say in its report what came of it."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import date, datetime, time
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.places.home_radius import home_of
from immich_memories.planning.one_event import is_one_event
from immich_memories.tracking.timed import timed
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix, Pictures
from immich_memories.tracks.fetch import fetch_tracks
from immich_memories.tracks.library import TrackLibrary, track_library
from immich_memories.tracks.line import epoch
from immich_memories.tracks.matching import (
    Film,
    Standout,
    TrackTally,
    match_tracks,
    outing_of_the_day,
    standout_outings,
)
from immich_memories.tracks.outings import outings_in
from immich_memories.tracks.places import with_places

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.timeperiod import DateRange
    from immich_memories.tracks.files import Listing

logger = logging.getLogger(__name__)


class RecordedOutings:
    """One look at the track folders for a scan of any number of years."""

    def __init__(self, library: TrackLibrary) -> None:
        self.library = library
        # Film generation can work with a partial refresh. Discovery marks years complete.
        library.scan()
        listing = library.kept.listing()
        self.waiting = listing.waiting
        self.recorded = outings_in(listing.tracks)

    def in_year(
        self, year: int, assets: list[Asset], captions: Mapping[str, str]
    ) -> dict[date, Standout]:
        """The stretch of each day its standout outing filled, on the pictures' clock."""
        from immich_memories.timeperiod import calendar_year

        if not self.recorded:
            return {}
        is_subject = _subject_check(())
        film = Film(
            windows=(calendar_year(year),),
            pictures=Pictures([_fix(asset, is_subject) for asset in assets]),
            cameras=HouseholdCameras(assets),
            captions_of=lambda _ids: captions,
        )
        return standout_outings(self.library, self.recorded, film)


def recorded_day(
    day: date, assets: list[Asset], config: Config, *, catalogued: bool, dry_run: bool
) -> Standout | None:
    """Try the scan's rule first, then the outing that fills the requested day."""
    from immich_memories.timeperiod import DateRange

    try:
        library = track_library()
        listing = library.kept.listing() if dry_run else library.refresh()
        if not listing.tracks:
            return None
        span = DateRange(datetime.combine(day, time.min), datetime.combine(day, time.max))
        is_subject = _subject_check(())
        film = Film(
            windows=(span,),
            pictures=Pictures([_fix(asset, is_subject) for asset in assets]),
            cameras=HouseholdCameras(assets),
            captions_of=lambda ids: _captions(config, ids),
            # A row already cleared the bar among a year's pictures.
            is_one_event=catalogued,
        )
        recorded = outings_in(listing.tracks)
        return standout_outings(library, recorded, film).get(day) or outing_of_the_day(
            library, recorded, film, day
        )
    # WHY: optional recordings must never prevent generation or leak paths in errors.
    except Exception as error:  # noqa: BLE001
        logger.warning("Day could not be checked for an outing: %s", type(error).__name__)
        return None


def _refresh(
    config: Config, windows: Sequence[DateRange], library: TrackLibrary
) -> tuple[Listing, dict[str, Any]]:
    # Scan first so an activity already on disk wins, even if it is in another format.
    listing = library.refresh()
    fetched = fetch_tracks(config.tracks, windows, library, listing)
    if not fetched:
        return listing, {}
    if any(result.added for result in fetched.values()):
        listing = library.kept.listing()
    return listing, {"sync": {source: asdict(result) for source, result in fetched.items()}}


@timed("tracks.match")
def find_film_tracks(
    config: Config,
    assets: Iterable[Asset],
    *,
    windows: Sequence[DateRange],
    memory_type: str | None,
    subjects: Sequence[str],
    shown: Iterable[str],
    client: SyncImmichClient | None,
    attempt_dir: Path | None,
    library: TrackLibrary | None = None,
) -> TrackTally | None:
    """Match the kept track files to this film, save its routes beside the cut, and count.

    `subjects` are the people the film names; the library's owner stands in when it names nobody.

    None when there are no track files or the search itself failed.
    """
    try:
        library = library or track_library()
        assets = list(assets)
        listing, sync = _refresh(config, windows, library)
        if not (listing.files or listing.away):
            if sync:
                _report(sync)
            return None
        is_subject = _subject_check(subjects)
        film = Film(
            windows=tuple(windows),
            pictures=Pictures([_fix(asset, is_subject) for asset in assets]),
            is_trip=memory_type == "trip",
            is_one_event=is_one_event(memory_type, {a.local_taken_at.date() for a in assets}),
            home=home_of(config.trips),
            captions_of=lambda asset_ids: _captions(config, asset_ids),
            cameras=HouseholdCameras.around(assets, client),
            shown=frozenset(shown),
        )
        routes, tally = match_tracks(library, film, listing)
        if client is not None and routes.days:
            asked = cache(client.search_places)
            routes = replace(
                routes, days=tuple(with_places(day, assets, asked) for day in routes.days)
            )
        if attempt_dir is not None and routes.days:
            routes.save(attempt_dir)
    # WHY: a track is an extra. Whatever is wrong with one, the film is made without it, and
    # only the kind of error is told: its message could hold a path or a position.
    except Exception as error:  # noqa: BLE001
        logger.warning("Track files were not used: %s", type(error).__name__)
        _report({"failed": type(error).__name__})
        return None
    _report({**asdict(tally), **sync})
    return tally


def tally_sentence(tally: TrackTally) -> str:
    """One line for the terminal: how many of the film's recordings are used."""
    sentence = f"Track files: {tally.found} from this period, {tally.used} matched to the film"
    reasons = [f"{count} {reason.replace('_', ' ')}" for reason, count in tally.not_used.items()]
    if reasons:
        sentence += f" (left out: {', '.join(reasons)})"
    if tally.clock_corrected:
        sentence += f". {tally.clock_corrected} recorded on another clock than the pictures"
    if tally.event_unknown:
        sentence += f". {tally.event_unknown} may be an event: the photos are not prepared"
    if tally.not_read:
        sentence += f". {tally.not_read} not read: too many files in the folders"
    if tally.waiting:
        sentence += f". {tally.waiting} not read yet: `tracks scan` reads them all"
    if tally.away:
        sentence += f". {tally.away} not used: their folder is not there now"
    return sentence


def _captions(config: Config, asset_ids: tuple[str, ...]) -> Mapping[str, str]:
    from immich_memories.analysis.preparation.prepared_captions import prepared_captions

    return prepared_captions(config, asset_ids)


def _subject_check(subjects: Sequence[str]) -> Callable[[Asset], bool]:
    """Whether a picture shows the film's person: the ones it names, else the library's owner."""
    if names := {_plain(name) for name in subjects}:
        return lambda asset: any(_plain(person.name) in names for person in asset.people)
    from immich_memories.people.companion import load_document
    from immich_memories.people.owner import owner_ids

    owner = owner_ids(load_document())
    return lambda asset: any(person.id in owner for person in asset.people)


def _plain(name: str) -> str:
    return " ".join(name.split()).casefold()


def _fix(asset: Asset, is_subject: Callable[[Asset], bool]) -> PictureFix:
    taken = asset.local_taken_at
    offset = taken.utcoffset()
    exif = asset.exif_info
    position = (
        (exif.latitude, exif.longitude)
        if exif is not None and exif.latitude is not None and exif.longitude is not None
        else None
    )
    return PictureFix(
        asset.id,
        epoch(taken),
        offset.total_seconds() if offset else 0.0,
        position,
        camera=(exif.model or None) if exif is not None else None,
        with_person=is_subject(asset),
        zoned=exif is not None and exif.time_zone not in (None, "", "UTC"),
    )


def _report(counts: dict[str, Any]) -> None:
    from immich_memories.tracking.timing import active

    if (collected := active()) is not None:
        collected.diagnostics["tracks"] = counts
