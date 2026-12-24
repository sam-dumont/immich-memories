"""Which albums are trips, for a night's discovery: read once per album, then remembered.

Automation has to know that an album and a trip are the same journey before it proposes
either. Only an album's pictures say so, which costs a read of the album, so each answer is
kept with the album's update stamp and count, and a night reads at most `MAX_READS` albums
it has no answer for.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import starmap
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.sources.album_trip import Span, album_trip_span, same_journey
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.security import write_secret_file

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.config.models.automation import TripsConfig

logger = logging.getLogger(__name__)

# Albums read in one night. The answers are kept, so a library with hundreds of unfilmed
# albums is worked through over a few nights, newest first.
MAX_READS = 20

_SCHEMA = "album-trips-v1"
_DAY = r"(\d{4}-\d{2}-\d{2})(?:T[0-9:.+Z-]+)?"
_TRIP_KEY = re.compile(rf"^trip:{_DAY}:{_DAY}:")
_ALBUM_KEY = re.compile(rf"^album:{_DAY}:{_DAY}:(?::(?P<id>[^:]+):\d+)?$")


@dataclass(frozen=True)
class AlbumTrips:
    """The journeys automation knows of: the albums it has read, and the films already made."""

    # Album id -> the trip it is, or None for an album that is no trip. An id that is absent
    # has not been read.
    by_album: Mapping[str, Span | None] = field(default_factory=dict)
    # Journeys an album film was already made of, by hand or by automation.
    filmed_albums: tuple[Span, ...] = ()
    # Journeys a trip film was already made of.
    filmed_trips: tuple[Span, ...] = ()

    def trip_already_filmed(self, span: Span) -> bool:
        """Whether an album film of this journey exists: its trip film would be a double."""
        return any(same_journey(span, made) for made in self.filmed_albums)

    def album_already_filmed(self, album_id: str, dates: Span) -> bool:
        """Whether a trip film of this album's journey exists.

        An album nobody has read yet is judged by its dates.
        """
        journey = self.by_album.get(album_id, dates)
        return journey is not None and any(same_journey(journey, t) for t in self.filmed_trips)


def read_album_trips(
    albums: Sequence[Mapping[str, Any]],
    generated_keys: Collection[str],
    trips: TripsConfig,
    *,
    due: Collection[str],
    since: date,
    read: Callable[[Mapping[str, Any]], Sequence[Asset]],
    memo_path: Path,
) -> AlbumTrips:
    """Read the albums that could double a trip, at most `MAX_READS` new ones a night.

    ``due`` are the albums automation would propose. The others that matter are the filmed
    ones that end after ``since``, as no trip older than that is proposed. ``read`` returns an
    album's pictures. A filmed album that is gone, or not read yet, counts by its film's dates.
    """
    if trips.home is None:
        return AlbumTrips()
    filmed = _filmed(albums, generated_keys)
    wanted = {album_id for album_id, span in filmed if span[1] >= since} | set(due)
    by_album = _answers(albums, wanted, trips, read, memo_path)
    journeys = starmap(by_album.get, filmed)
    return AlbumTrips(
        by_album,
        tuple({journey for journey in journeys if journey is not None}),
        tuple({span for key in generated_keys if (span := _key_span(_TRIP_KEY, key))}),
    )


def album_films(generated_keys: Collection[str]) -> bool:
    """Whether any film was made of an album, so its journey may be a trip's."""
    return any(_ALBUM_KEY.match(key) for key in generated_keys)


def without_doubles(candidates: Iterable[MemoryCandidate]) -> list[MemoryCandidate]:
    """One film per journey: an album somebody named stands for the trip it is."""
    candidates = list(candidates)
    named = [
        (c.date_range_start, c.date_range_end)
        for c in candidates
        if c.category is CandidateCategory.TRIP and c.extra_params.get("album_id")
    ]
    return [
        c
        for c in candidates
        if c.category is not CandidateCategory.TRIP
        or c.extra_params.get("album_id")
        or not any(same_journey((c.date_range_start, c.date_range_end), span) for span in named)
    ]


def _key_span(pattern: re.Pattern[str], key: str) -> Span | None:
    match = pattern.match(key)
    if match is None:
        return None
    try:
        return date.fromisoformat(match[1]), date.fromisoformat(match[2])
    except ValueError:
        return None


def _filmed(
    albums: Sequence[Mapping[str, Any]], generated_keys: Collection[str]
) -> list[tuple[str, Span]]:
    """Each film made of an album: the album it names, and its dates.

    An automatic film's key names its album. One made by hand names only the album's first and
    last day, so it is the album with those dates; no album has them once it has grown.
    """
    by_dates = {(str(a.get("startDate"))[:10], str(a.get("endDate"))[:10]): a["id"] for a in albums}
    found = []
    for key in generated_keys:
        span = _key_span(_ALBUM_KEY, key)
        match = _ALBUM_KEY.match(key)
        if span is None or match is None:
            continue
        dates = (span[0].isoformat(), span[1].isoformat())
        found.append((match["id"] or by_dates.get(dates, ""), span))
    return found


def _answers(
    albums: Sequence[Mapping[str, Any]],
    wanted: Collection[str],
    trips: TripsConfig,
    read: Callable[[Mapping[str, Any]], Sequence[Asset]],
    memo_path: Path,
) -> dict[str, Span | None]:
    """Each wanted album's trip, from an earlier night's answer where the album has not changed."""
    rules = hashlib.sha256(trips.model_dump_json().encode()).hexdigest()
    remembered = _load(memo_path, rules)
    kept: dict[str, Any] = {}
    reads = 0
    asked = [album for album in albums if album["id"] in wanted]
    for album in sorted(asked, key=lambda a: str(a.get("endDate") or ""), reverse=True):
        revision = [album.get("updatedAt"), album.get("assetCount")]
        entry = remembered.get(album["id"])
        if entry and entry["revision"] == revision:
            kept[album["id"]] = entry
            continue
        if reads == MAX_READS:
            continue
        reads += 1
        try:
            span = album_trip_span(read(album), trips)
        except Exception as exc:  # WHY: an unreadable album costs its answer, not the night
            logger.warning("An album could not be read for a trip (%s)", type(exc).__name__)
            continue
        kept[album["id"]] = {
            "revision": revision,
            "trip": [day.isoformat() for day in span] if span else None,
        }
    # An album nobody asked for tonight may be asked for again; one Immich no longer has is not.
    listed = {album["id"] for album in albums}
    _save(memo_path, rules, {k: v for k, v in remembered.items() if k in listed} | kept)
    return {
        album_id: _as_span(entry["trip"]) if entry["trip"] else None
        for album_id, entry in kept.items()
    }


def _as_span(days: Sequence[str]) -> Span:
    return date.fromisoformat(days[0]), date.fromisoformat(days[1])


def _load(path: Path, rules: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema"] != _SCHEMA or data["rules"] != rules:
            return {}
        return dict(data["albums"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _save(path: Path, rules: str, albums: Mapping[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_secret_file(path, json.dumps({"schema": _SCHEMA, "rules": rules, "albums": albums}))
    except OSError as exc:  # WHY: an answer that cannot be kept only costs the next night a read
        logger.warning("Could not keep the album trips (%s)", type(exc).__name__)
