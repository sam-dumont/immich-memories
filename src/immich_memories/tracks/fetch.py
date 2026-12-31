"""One owner's recordings, read only for a film's dates."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic

import httpx
from pydantic import BaseModel, Field, ValidationError

from immich_memories.config.models.resources import has_unresolved_env_reference
from immich_memories.config.models.tracks import TracksConfig
from immich_memories.db.leases import LeaseHeldError
from immich_memories.security import write_secret_file
from immich_memories.timeperiod import DateRange
from immich_memories.tracks.files import Listing
from immich_memories.tracks.index import READER_VERSION
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.reading import MAX_TRACK_BYTES, TrackProblem, TrackUnreadable
from immich_memories.tracks.sources import downloaded_track

logger = logging.getLogger(__name__)
_INTERVALS = "https://intervals.icu/api/v1"
_GARMIN = "https://personal.connectapi.garmin.com"
_PAGE = 99
_AUTH_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"


@dataclass
class FetchResult:
    """Only these counters and known reason codes can reach logs and the film report."""

    added: int = 0
    duplicates: int = 0
    skipped: int = 0
    expiring: bool = False
    failed: str = ""


class _RateLimit(Exception):
    def __init__(self, value: str) -> None:
        super().__init__()
        try:
            self.until = (
                time.time() + int(value)
                if value.isdecimal()
                else parsedate_to_datetime(value).timestamp()
            )
        except (ValueError, TypeError, OverflowError):
            self.until = time.time() + 60


class _Rejected(Exception):
    pass


class _Session:
    """One bounded search. Leave time for the cut even on the first film of a year."""

    def __init__(self, transport: httpx.BaseTransport) -> None:
        self.transport = transport
        self.until = monotonic() + 10
        self.next_request = 0.0
        self.auth = ""

    def _remaining(self) -> float:
        remaining = self.until - monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def request(self, url: str, method: str = "GET", **params: str) -> bytes:
        """Send credentials only to the selected host, without following a redirect."""
        # Intervals.icu allows ten calls per second.
        if (wait := self.next_request - monotonic()) > 0:
            time.sleep(wait)
        self.next_request = monotonic() + 0.11
        # The transport keeps redirects off and dates and IDs out of the httpx client's request log.
        request = httpx.Request(
            method,
            url,
            params=params,
            headers={
                "Authorization": self.auth,
                "Accept-Encoding": "identity",
                "User-Agent": "Immich-Memories",
            },
            extensions={"timeout": httpx.Timeout(min(3.0, self._remaining())).as_dict()},
        )
        with closing(self.transport.handle_request(request)) as response:
            _check_response(response)
            data = bytearray()
            for block in response.iter_bytes():
                self._remaining()
                if len(data) + len(block) > MAX_TRACK_BYTES:
                    raise TrackUnreadable(TrackProblem.TOO_LARGE)
                data.extend(block)
            return bytes(data)


def _check_response(response: httpx.Response) -> None:
    if response.status_code == 429 or (response.is_error and "Retry-After" in response.headers):
        raise _RateLimit(response.headers.get("Retry-After", "60"))
    if response.status_code in {401, 403}:
        raise _Rejected
    if response.status_code == 404:
        raise TrackUnreadable(TrackProblem.NO_ACCESS)
    if (
        response.status_code != 200
        or response.headers.get("content-encoding", "identity") != "identity"
    ):
        raise ValueError


_Activities = Iterator[tuple[str, str]]
_Provider = Callable[[_Session, str, Sequence[DateRange]], _Activities]


def _on_days(start: str, window: DateRange) -> bool:
    return window.start.date().isoformat() <= start[:10] <= window.end.date().isoformat()


def _garmin(session: _Session, key: str, windows: Sequence[DateRange]) -> _Activities:
    session.auth = f"ApiKey {key}"
    token = session.request(_GARMIN + _AUTH_PATH, "POST").decode("ascii").strip()
    session.auth = f"Bearer {token}"
    for window in windows:
        start = 0
        while True:
            rows = json.loads(
                session.request(
                    _GARMIN + "/activitylist-service/activities/search/activities",
                    startDate=window.start.date().isoformat(),
                    endDate=window.end.date().isoformat(),
                    start=str(start),
                    limit=str(_PAGE),
                )
            )
            for row in rows:
                if not _on_days(row["startTimeLocal"], window) or row.get("hasPolyline") is False:
                    continue
                url = _GARMIN + f"/download-service/files/activity/{int(row['activityId'])}"
                yield "garmin", url
            if len(rows) < _PAGE:
                break
            start += len(rows)


def _intervals(session: _Session, key: str, windows: Sequence[DateRange]) -> _Activities:
    session.auth = "Basic " + base64.b64encode(f"API_KEY:{key}".encode()).decode("ascii")
    for window in windows:
        rows = session.request(
            _INTERVALS + "/athlete/0/activities",
            oldest=window.start.date().isoformat(),
            newest=window.end.date().isoformat(),
            fields="id,source,start_date_local,device_name,trainer",
        )
        for row in json.loads(rows):
            source = row.get("source")
            if not source or source in {"STRAVA", "MANUAL"} or row.get("trainer"):
                continue
            if not _on_days(row["start_date_local"], window) or not re.fullmatch(
                r"[a-zA-Z0-9_-]{1,64}", row["id"]
            ):
                continue
            garmin = source == "GARMIN_CONNECT" or "garmin" in str(row.get("device_name")).lower()
            yield (
                "intervals-garmin" if garmin else "intervals",
                _INTERVALS + f"/activity/{row['id']}/file",
            )


class _Receipts(BaseModel):
    # A provider URL's digest points to the file kept for that activity, including uploads.
    retry_at: float = 0
    kept: dict[str, str] = Field(default_factory=dict)
    # Let the next cut reach later rides even if the first page is all indoor sessions.
    without_route: dict[str, int] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path, listing: Listing) -> _Receipts:
        try:
            receipts = cls.model_validate_json(path.read_bytes())
        except (FileNotFoundError, ValidationError):
            return cls()
        current = {f.id for f in (*listing.tracks, *listing.duplicates)}
        receipts.kept = {k: v for k, v in receipts.kept.items() if v in current}
        return receipts


def _download(
    session: _Session,
    activities: _Activities,
    library: TrackLibrary,
    receipts: _Receipts,
    result: FetchResult,
) -> None:
    for name, url in activities:
        fingerprint = hashlib.sha256(url.encode()).hexdigest()
        if (
            fingerprint in receipts.kept
            or receipts.without_route.get(fingerprint) == READER_VERSION
        ):
            continue
        try:
            data = downloaded_track(session.request(url))
            added = library.add(data, name)
        except TrackUnreadable as error:
            if error.problem in (TrackProblem.NO_ROUTE, TrackProblem.NOT_OUTDOORS):
                receipts.without_route[fingerprint] = READER_VERSION
            result.skipped += 1
            continue
        receipts.kept[fingerprint] = added.track.id
        if added.new:
            result.added += 1
        else:
            result.duplicates += 1


def _fetch(
    source: str,
    provider: _Provider,
    key: str,
    windows: Sequence[DateRange],
    library: TrackLibrary,
    listing: Listing,
    result: FetchResult,
) -> None:
    if has_unresolved_env_reference(key):
        raise _Rejected
    with library.fetch_lease(source):
        path = library.folder / f".fetch-{source}.json"
        receipts = _Receipts.load(path, listing)
        if receipts.retry_at > time.time():
            result.failed = "rate_limit"
            return
        try:
            with httpx.HTTPTransport() as transport:
                session = _Session(transport)
                _download(session, provider(session, key, windows), library, receipts, result)
        except _RateLimit as limited:
            receipts.retry_at = limited.until
            result.failed = "rate_limit"
        finally:
            write_secret_file(path, receipts.model_dump_json())


def fetch_tracks(
    config: TracksConfig, windows: Sequence[DateRange], library: TrackLibrary, listing: Listing
) -> dict[str, FetchResult]:
    """Import the owner's activities into the upload folder before matching this cut."""
    if not windows:
        return {}
    results = {}
    providers = (
        ("garmin", _garmin, config.garmin.api_key, "Garmin"),
        ("intervals", _intervals, config.intervals.api_key, "Intervals.icu"),
    )
    for source, provider, key, label in providers:
        if not key.strip():
            continue
        result = FetchResult()
        results[source] = result
        try:
            result.expiring = source == "garmin" and config.garmin.expires_soon
            if result.expiring:
                logger.warning(
                    "The Garmin key expires within a week or has expired. Replace it in track settings."
                )
            _fetch(source, provider, key.strip(), windows, library, listing, result)
        except LeaseHeldError:
            result.failed = "busy"
        except _Rejected:
            result.failed = "authorization"
        except (TimeoutError, httpx.TimeoutException):
            result.failed = "timed_out"
        # WHY: a failed provider must leave the local tracks usable. A remote error can include credentials.
        except Exception:  # noqa: BLE001
            result.failed = "unavailable"
        if result.failed:
            logger.warning(
                "%s track download stopped (%s). Using the files already here.",
                label,
                result.failed,
            )
    return results
