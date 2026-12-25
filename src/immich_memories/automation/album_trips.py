"""Which albums are trips, and which hold what a film already showed, for a night's discovery.

Automation has to know that an album and a trip are the same journey, or that two albums hold
the same pictures, before it proposes either. Only an album's pictures say so, which costs a
read of the album, so each answer is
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
from itertools import chain, starmap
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

_SCHEMA = "album-trips-v2"
# An album is a double when a filmed album holds this much of it.
_SAME_PICTURES_SHARE = 0.5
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
    # Albums most of whose pictures are in another album that has its film.
    doubles: frozenset[str] = frozenset()

    def trip_already_filmed(self, span: Span) -> bool:
        """Whether this journey has a film, of the trip or of an album of it."""
        return any(same_journey(span, made) for made in (*self.filmed_albums, *self.filmed_trips))

    def album_already_filmed(self, album_id: str, dates: Span) -> bool:
        """Whether the journey this album is, or most of its pictures, already has a film.

        An album nobody has read yet is judged by its dates.
        """
        if album_id in self.doubles:
            return True
        journey = self.by_album.get(album_id, dates)
        return journey is not None and self.trip_already_filmed(journey)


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
    """Read the albums that could double a film, at most `MAX_READS` new ones a night.

    ``due`` are the albums automation would propose. The others that matter are the filmed
    ones that share days with those, and the ones that end after ``since``, as no trip older
    than that is proposed. ``read`` returns an album's pictures. A filmed album that is gone,
    or not read yet, counts by its film's dates. Without a home base nothing is a trip, and
    only the albums that share days are read.
    """
    filmed = _filmed(albums, generated_keys)
    pairs = _sharing_days(albums, due, filmed)
    wanted = set(chain.from_iterable(pairs))
    if trips.home is not None:
        wanted |= {album_id for album_id, span in filmed if span[1] >= since} | set(due)
    answers = _answers(albums, wanted, trips, read, memo_path)
    by_album = {album_id: answer.trip for album_id, answer in answers.items()}
    journeys = starmap(by_album.get, filmed)
    return AlbumTrips(
        by_album,
        tuple({journey for journey in journeys if journey is not None}),
        tuple({span for key in generated_keys if (span := _key_span(_TRIP_KEY, key))}),
        _doubles(pairs, answers),
    )


@dataclass(frozen=True)
class _Answer:
    """What one album's pictures said: the trip it is, and which pictures they are."""

    trip: Span | None
    pictures: frozenset[str]


def _sharing_days(
    albums: Sequence[Mapping[str, Any]], due: Collection[str], filmed: Sequence[tuple[str, Span]]
) -> list[tuple[str, str]]:
    """Each album that is due with each filmed one it shares a day with."""
    days = {album["id"]: _album_span(album) for album in albums}
    return [
        (album_id, other)
        for album_id in due
        for other, span in filmed
        if other and other != album_id and _share_a_day(days.get(album_id), span)
    ]


def _doubles(pairs: Sequence[tuple[str, str]], answers: Mapping[str, _Answer]) -> frozenset[str]:
    """The albums most of whose pictures are in the filmed album they are paired with."""
    found = set()
    for album_id, other in pairs:
        if album_id in answers and other in answers:
            pictures = answers[album_id].pictures
            shared = len(pictures & answers[other].pictures)
            if shared and shared >= _SAME_PICTURES_SHARE * len(pictures):
                found.add(album_id)
    return frozenset(found)


def _album_span(album: Mapping[str, Any]) -> Span | None:
    try:
        first, last = (str(album.get(name))[:10] for name in ("startDate", "endDate"))
        return date.fromisoformat(first), date.fromisoformat(last)
    except ValueError:
        return None


def _share_a_day(one: Span | None, other: Span) -> bool:
    return one is not None and one[0] <= other[1] and other[0] <= one[1]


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
) -> dict[str, _Answer]:
    """What each wanted album is, from an earlier night's answer where it has not changed."""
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
            pictures = read(album)
            span = album_trip_span(pictures, trips)
        except Exception as exc:  # WHY: an unreadable album costs its answer, not the night
            logger.warning("An album could not be read for a trip (%s)", type(exc).__name__)
            continue
        kept[album["id"]] = {
            "revision": revision,
            "trip": [day.isoformat() for day in span] if span else None,
            "pictures": sorted(_short(asset.id) for asset in pictures),
        }
    # An album nobody asked for tonight may be asked for again; one Immich no longer has is not.
    listed = {album["id"] for album in albums}
    _save(memo_path, rules, {k: v for k, v in remembered.items() if k in listed} | kept)
    return {
        album_id: _Answer(
            _as_span(entry["trip"]) if entry["trip"] else None, frozenset(entry["pictures"])
        )
        for album_id, entry in kept.items()
    }


def _short(asset_id: str) -> str:
    # Enough to tell a library's pictures apart; the file stays small and names none of them.
    return hashlib.sha256(asset_id.encode()).hexdigest()[:12]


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
