"""Find a film's tracks while it is being made, and say in its report what came of it."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict
from datetime import date
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.places.home_radius import home_of
from immich_memories.tracking.timed import timed
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix, Pictures
from immich_memories.tracks.library import TrackLibrary, track_library
from immich_memories.tracks.line import epoch
from immich_memories.tracks.matching import Film, TrackTally, match_tracks

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.timeperiod import DateRange

logger = logging.getLogger(__name__)

_PAGE = 1000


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

    None when there are no track files, or when the search itself failed: a film never waits on
    a track.
    """
    try:
        library = library or track_library()
        listing = library.refresh()
        if not (listing.files or listing.away):
            return None
        is_subject = _subject_check(subjects)
        film = Film(
            windows=tuple(windows),
            pictures=Pictures([_fix(asset, is_subject) for asset in assets]),
            is_trip=memory_type == "trip",
            home=home_of(config.trips),
            captions_of=lambda asset_ids: _captions(config, asset_ids),
            cameras=HouseholdCameras(partial(_days_used, client) if client else None),
            shown=frozenset(shown),
        )
        routes, tally = match_tracks(library, film, listing)
        if attempt_dir is not None and routes.days:
            routes.save(attempt_dir)
    # WHY: a track is an extra. Whatever is wrong with one, the film is made without it, and
    # only the kind of error is told: its message could hold a path or a position.
    except Exception as error:  # noqa: BLE001
        logger.warning("Track files were not used: %s", type(error).__name__)
        _report({"failed": type(error).__name__})
        return None
    _report(asdict(tally))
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


def _days_used(client: SyncImmichClient, camera: str, enough: int) -> int:
    """On how many days the library has pictures by this camera, counted up to `enough`."""
    days: set[date] = set()
    page: int | None = 1
    while page and len(days) < enough:
        found = client.search_metadata(camera_model=camera, page=page, size=_PAGE)
        days |= {asset.local_taken_at.date() for asset in found.all_assets}
        page = int(found.next_page) if found.next_page else None
    return len(days)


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
    )


def _report(counts: dict[str, Any]) -> None:
    from immich_memories.tracking.timing import active

    if (collected := active()) is not None:
        collected.diagnostics["tracks"] = counts
