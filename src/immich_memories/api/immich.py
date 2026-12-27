"""Immich API client."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from immich_memories.api.album_refs import AlbumRef, FilmScope
from immich_memories.api.album_service import AlbumService
from immich_memories.api.all_assets_service import AllAssetsService
from immich_memories.api.asset_service import READ_RETRY_DELAYS, TRANSIENT_STATUS, AssetService
from immich_memories.api.compatibility import (
    ApiVersionPolicy,
    ResolvedApiVersion,
    resolve_api_version,
)
from immich_memories.api.error_response import parse_error_response
from immich_memories.api.film_label import FilmLabel
from immich_memories.api.film_relabel import FilmRelabeler, RelabelOutcome
from immich_memories.api.local_network import local_network_hint
from immich_memories.api.models import (
    Asset,
    AssetFace,
    AssetType,
    MetadataSearchResult,
    Person,
    Place,
    ServerInfo,
    Stack,
    TimeBucket,
    UserInfo,
)
from immich_memories.api.outage import OutageRequest, OutageWatch, server_answers
from immich_memories.api.permissions import ApiKeyCapabilities
from immich_memories.api.person_service import PersonService
from immich_memories.api.request_round import RequestRound
from immich_memories.api.search_service import SearchService
from immich_memories.api.upload_fields import UploadWaits
from immich_memories.logging_config import TRIED_AGAIN
from immich_memories.security import sanitize_error_message

if TYPE_CHECKING:
    from immich_memories.timeperiod import DateRange

logger = logging.getLogger(__name__)

# The last compatibility answer logged per server URL.
_announced_compatibility: dict[str, tuple[str, str, str]] = {}


_RETRYABLE_STATUS = TRANSIENT_STATUS
_WRITE_RETRY_DELAYS = (1.0, 2.0)
_SEARCH_READS = frozenset({"/search/metadata", "/search/statistics"})
# Bound each initial connect attempt so the backoff budget is not multiplied by long timeouts.
_FIRST_CONTACT_CONNECT_SECONDS = 5.0
# Requests in a row that exhaust their retries on a connect or read error. One flaky call
# resets on the next answer; a server that has gone away does not, and a month's cut used to
# spend ten minutes finding that out one request at a time.
UNREACHABLE_AFTER_REQUESTS = 3


# The endpoints that serve a file from disk, which can fail while the rest of Immich answers.
_READS_A_FILE = re.compile(r"/assets/[^/]+/(?:thumbnail|original|video/playback)")


def _request_retry_delays(method: str, endpoint: str, *, retry: bool = True) -> tuple[float, ...]:
    if not retry:
        return ()
    if method in {"GET", "HEAD"} or (method == "POST" and endpoint in _SEARCH_READS):
        return READ_RETRY_DELAYS
    return _WRITE_RETRY_DELAYS


class ImmichAPIError(Exception):
    """Base exception for Immich API errors."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        correlation_id: str | None = None,
        details: dict[str, Any] | list[Any] | str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.correlation_id = correlation_id
        self.details = details


class ImmichStoppedAnswering(Exception):
    """Immich refused connection after connection; the run stops instead of retrying on.

    Not an ImmichAPIError on purpose: the preparation loops catch that per item and carry
    on, which is the retry storm this ends.
    """


class ImmichNotConfiguredError(ValueError):
    """No Immich URL or API key is set yet: a fresh install, not a failure."""


class ImmichAuthError(ImmichAPIError):
    """Authentication error with Immich API."""

    pass


class ImmichNotFoundError(ImmichAPIError):
    """Resource not found error."""

    pass


class ImmichClient:
    """Client for interacting with the Immich API.

    Composes 5 services via constructor injection:
    - SearchService, AllAssetsService, AssetService, PersonService, AlbumService
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 30.0,
        api_version: ApiVersionPolicy | str = "auto",
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        try:
            self._api_version_policy = ApiVersionPolicy(api_version)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"api_version must be one of 'auto', 'v2', 'v3' or 'v4'; got {api_version!r}"
            ) from e

        if not self.base_url:
            raise ImmichNotConfiguredError("Immich URL not configured")
        if not self.api_key:
            raise ImmichNotConfiguredError("Immich API key not configured")

        self._client: httpx.AsyncClient | None = None
        self._resolved_api_version: ResolvedApiVersion | None = (
            None
            if self._api_version_policy is ApiVersionPolicy.AUTO
            else resolve_api_version(self._api_version_policy, None)
        )
        self._api_version_lock = asyncio.Lock()
        self._unreachable_requests = 0
        self._has_answered = False
        # Set while this client serves a run: its requests then wait out an Immich that is away.
        self.outage_watch: OutageWatch | None = None
        self._key_capabilities: ApiKeyCapabilities | None = None
        self._key_capabilities_lock = asyncio.Lock()

        # Wire composed services
        self.search = SearchService(self._request)
        self.all_assets = AllAssetsService(self.search)
        self.assets = AssetService(
            self._request, self.base_url, lambda: self.client, self._outage_request
        )
        self.people = PersonService(self._request)
        self.albums = AlbumService(self._request, self.get_api_version, self.get_key_capabilities)
        self.film_relabeler = FilmRelabeler(self.albums, self._request, self.get_key_capabilities)

    @property
    def api_version_policy(self) -> ApiVersionPolicy:
        """The API version this client was asked to use, before any server answered."""
        return self._api_version_policy

    @property
    def client(self) -> httpx.AsyncClient:
        """Get or create the HTTP client."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "x-api-key": self.api_key,
                    "Accept": "application/json",
                },
                timeout=self.timeout,
            )
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> ImmichClient:
        return self

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: object,
    ) -> None:
        await self.close()

    def _check_response(self, response: httpx.Response) -> dict | list | bytes:
        """Check response status and return parsed body, or raise on error."""
        if response.status_code == 401:
            error = parse_error_response(response)
            raise ImmichAuthError(
                "Invalid API key",
                status_code=error.status_code,
                correlation_id=error.correlation_id,
                details=error.body,
            )
        if response.status_code == 404:
            error = parse_error_response(response)
            raise ImmichNotFoundError(
                "Resource not found",
                status_code=error.status_code,
                correlation_id=error.correlation_id,
                details=error.body,
            )
        if response.status_code in _RETRYABLE_STATUS:
            error = parse_error_response(response)
            raise ImmichAPIError(
                error.message.replace(self.api_key, "***")
                if error.body is not None
                else f"Server error: {response.status_code}",
                status_code=error.status_code,
                correlation_id=error.correlation_id,
                details=error.body,
            )
        if response.status_code >= 400:
            error = parse_error_response(response)
            raise ImmichAPIError(
                error.message.replace(self.api_key, "***"),
                status_code=error.status_code,
                correlation_id=error.correlation_id,
                details=error.body,
            )

        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            return response.json()
        if "text/html" in content_type:
            # No Immich endpoint answers with a web page; a sign-in proxy in front of it
            # does, with a 200, once its session lapses mid-run (#2354).
            raise ImmichAPIError(
                "Immich answered with a web page, not JSON; a sign-in proxy in front of it "
                "may have to let this app's API key through",
                status_code=response.status_code,
            )
        return response.content

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        """Return True if the exception warrants a retry."""
        if isinstance(exc, (ImmichAuthError, ImmichNotFoundError)):
            return False
        return isinstance(exc, ImmichAPIError) and exc.status_code in _RETRYABLE_STATUS

    def _reachable_name(self) -> str:
        """The host and port to name in diagnostics -- never `netloc`, whose
        `user:pass@` would print a credential embedded in the URL."""
        parts = urlsplit(self.base_url)
        host = parts.hostname or self.base_url
        return f"{host}:{parts.port}" if parts.port else host

    def _request_error(self, exc: httpx.RequestError) -> ImmichAPIError:
        """Build a client-aware sanitized transport diagnostic."""
        safe_message = sanitize_error_message(str(exc)).replace(self.api_key, "***")
        # A timeout stringifies to "", so the exception type is the only reason left.
        reason = f"{type(exc).__name__}: {safe_message}" if safe_message else type(exc).__name__
        message = f"Request failed: cannot reach {self._reachable_name()} ({reason})"
        if hint := local_network_hint(exc, urlsplit(self.base_url).hostname or ""):
            message = f"{message}. {hint}"
        return ImmichAPIError(message)

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        before_retry: Callable[[], Awaitable[Any]] | None = None,
        retry: bool = True,
        **kwargs,
    ) -> dict | list | bytes:
        """Make an API request with retry on transient failures.

        Reads wait through 45 seconds of backoff on transient failures. Writes
        retain two retries. The initial permission probe disables retries so startup
        fails promptly. Non-retryable errors (401, 404, other 4xx) raise immediately.

        ``before_retry`` runs after each backoff, before the request is sent
        again; anything it returns other than None is taken as the answer and
        nothing is re-sent. A write that may already have landed uses it to look
        before repeating itself; it is skipped when the connection itself failed,
        since then nothing reached Immich.
        """
        url = f"/api{endpoint}"
        logger.debug(f"Request: {method} {url}")
        if self._unreachable_requests >= UNREACHABLE_AFTER_REQUESTS:
            raise self._stopped_answering()

        delays = _request_retry_delays(method, endpoint, retry=retry)
        reads_file = method == "GET" and _READS_A_FILE.fullmatch(endpoint) is not None
        outage = self._outage_request(url, endpoint if reads_file else "") if retry else None
        spent = await self._until_answered(method, url, kwargs, (delays, before_retry), outage)
        if spent.answered:
            return spent.answer

        self._note_unreachable(spent.error, outage)
        final = self._final_error(spent.error)
        if final is spent.error:
            raise final
        # The hint wraps an already-redacted message; chaining the original would carry it twice.
        raise final from None

    async def _until_answered(
        self,
        method: str,
        url: str,
        kwargs: dict[str, Any],
        policy: tuple[tuple[float, ...], Callable[[], Awaitable[Any]] | None],
        outage: OutageRequest | None,
    ) -> RequestRound:
        """Rounds of attempts, waiting for an Immich that is away between two of them."""
        delays, before_retry = policy
        while True:
            spent = RequestRound(delays if outage is None else outage.delays(delays), before_retry)
            await self._attempt(method, url, kwargs, spent, outage)
            if outage is None or not spent.transient:
                return spent
            if spent.answered:
                outage.answered()
                return spent
            if not await outage.again(refused=spent.refused):
                return spent
            # The wait hides which attempt landed, so a write always looks first.
            if await spent.settled_already():
                return spent

    async def _attempt(
        self,
        method: str,
        url: str,
        kwargs: dict[str, Any],
        spent: RequestRound,
        outage: OutageRequest | None,
    ) -> None:
        """Send the request through one round of its own backoff."""
        attempts = len(spent.delays) + 1
        for attempt, backoff in enumerate((*spent.delays, None), 1):
            await self._send(method, url, kwargs, spent)
            if spent.answered or not spent.transient or backoff is None:
                return
            if outage is not None and outage.joins_the_wait():
                return
            logger.warning(
                f"{method} {url} attempt {attempt} failed ({spent.error}); "
                f"retrying ({attempt + 1}/{attempts}) in {backoff:.1f}s",
                extra=TRIED_AGAIN,
            )
            await asyncio.sleep(backoff)
            if not spent.unsent and await spent.settled_already():
                return

    async def _send(
        self, method: str, url: str, kwargs: dict[str, Any], spent: RequestRound
    ) -> None:
        spent.unsent = False
        try:
            response = await self.client.request(method, url, **self._first_contact(kwargs))
            self._has_answered = True
            spent.answer = self._check_response(response)
            spent.answered = True
            self._unreachable_requests = 0
        # A restarting Immich or proxy closes a pooled keep-alive connection without an
        # answer; httpx names that a protocol error, but it is as transient (#2350).
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as e:
            spent.error = self._request_error(e)
            spent.unsent = isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
        except ImmichAPIError as e:
            if not self._is_retryable(e):
                raise
            spent.error = e
        except httpx.RequestError as e:
            spent.error, spent.transient = self._request_error(e), False

    def ride_out_outages(self, watch: OutageWatch | None) -> None:
        """Wait on ``watch`` when Immich goes away; None goes back to failing at once."""
        self.outage_watch = watch
        if watch is not None and self._has_answered:
            watch.heard_from(self.base_url)

    def _outage_request(self, url: str, file: str) -> OutageRequest | None:
        """This request's way through an outage, while a run's watch is on this client."""
        if self.outage_watch is None:
            return None
        # `/users/me` reads the database, which a server still starting up may not have yet.
        return self.outage_watch.request(
            self.base_url,
            asks_server=lambda: server_answers(self.client, "/api/users/me"),
            asks_file=(lambda: server_answers(self.client, url)) if file else None,
            file=file,
        )

    def _final_error(self, last_exception: Exception | None) -> Exception:
        if (
            not self._has_answered
            and isinstance(last_exception, ImmichAPIError)
            and last_exception.status_code is None
        ):
            return ImmichAPIError(
                f"{last_exception}; Immich has not answered yet, rerun the same command "
                "once it does"
            )
        return last_exception or ImmichAPIError("Request failed after retries")

    def _first_contact(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if self._has_answered or "timeout" in kwargs:
            return kwargs
        return kwargs | {
            "timeout": httpx.Timeout(self.timeout, connect=_FIRST_CONTACT_CONNECT_SECONDS)
        }

    def _note_unreachable(self, error: Exception | None, outage: OutageRequest | None) -> None:
        if outage is not None:
            # The run waited already. A render goes on with what it has; anything else stops.
            watch = outage.watch
            if watch.stops_the_run and watch.server_is_gone(self.base_url):
                raise self._stopped_answering() from error
            return
        if not isinstance(error, ImmichAPIError) or error.status_code is not None:
            return
        self._unreachable_requests += 1
        if self._unreachable_requests >= UNREACHABLE_AFTER_REQUESTS:
            raise self._stopped_answering() from error

    def _stopped_answering(self) -> ImmichStoppedAnswering:
        return ImmichStoppedAnswering(
            f"Immich at {self._reachable_name()} stopped answering; what was prepared is kept; "
            "rerun the same command to continue"
        )

    async def get_server_info(self, *, retry: bool = True) -> ServerInfo:
        """Get server version information."""
        data = await self._request("GET", "/server/version", retry=retry)
        try:
            return ServerInfo.model_validate(data)
        except ValidationError as e:
            raise ImmichAPIError(
                "Malformed Immich server version response from /api/server/version: "
                "expected numeric major, minor, and patch fields"
            ) from e

    async def get_api_version(self, *, retry: bool = True) -> ResolvedApiVersion:
        """Resolve the Immich API major version used by this client.

        ``retry=False`` makes the first contact fail at once (preflight uses it).
        """
        if self._resolved_api_version is not None:
            return self._resolved_api_version
        async with self._api_version_lock:
            if self._resolved_api_version is None:
                server_info = await self.get_server_info(retry=retry)
                self._resolved_api_version = resolve_api_version(
                    self._api_version_policy, server_info.major
                )
                answer = (
                    server_info.version_string,
                    self._api_version_policy.value,
                    self._resolved_api_version.value,
                )
                # Routine health checks need no announcement; a change of API mode does.
                previous = _announced_compatibility.get(self.base_url)
                level = (
                    logging.INFO
                    if previous is not None and previous[2] != answer[2]
                    else logging.DEBUG
                )
                _announced_compatibility[self.base_url] = answer
                logger.log(
                    level, "Immich API compatibility: server=%s mode=%s resolved=%s", *answer
                )
            return self._resolved_api_version

    async def get_current_user(self) -> UserInfo:
        """Get current user information."""
        data = await self._request("GET", "/users/me")
        if not isinstance(data, dict):
            raise ImmichAPIError(
                f"Unexpected API response format: expected object, got {type(data).__name__}"
            )
        try:
            return UserInfo(**data)
        except ValidationError as e:
            raise ImmichAPIError(f"Unexpected API response format: {e}") from e

    async def get_key_capabilities(self) -> ApiKeyCapabilities:
        """Read this key's rights once per client; malformed replies cannot grant access."""
        async with self._key_capabilities_lock:
            if self._key_capabilities is None:
                watch = self.outage_watch
                known = watch is not None and watch.worth_waiting_for(self.base_url)
                data = await self._request("GET", "/api-keys/me", retry=self._has_answered or known)
                permissions = data.get("permissions") if isinstance(data, dict) else None
                if not isinstance(permissions, list) or not all(
                    isinstance(permission, str) for permission in permissions
                ):
                    raise ImmichAPIError("Malformed API key permissions response")
                self._key_capabilities = ApiKeyCapabilities(frozenset(permissions))
        return self._key_capabilities

    async def require_read_permissions(self) -> None:
        """Stop before source processing when this key cannot read a complete film."""
        (await self.get_key_capabilities()).require_read()

    async def validate_connection(self) -> bool:
        """Validate the connection to Immich.

        Returns:
            True if connection is valid.

        Raises:
            ImmichAPIError: If connection fails.
        """
        try:
            await self.get_current_user()
            return True
        except ImmichAPIError:
            raise

    async def generated_asset_ids(
        self, within: Sequence[DateRange] | None = None
    ) -> frozenset[str]:
        """The assets this library still holds under this app's provenance tag."""
        return await self.albums.generated_asset_ids(within)

    # ---- Delegate to SearchService ----

    async def search_metadata(
        self,
        person_ids: list[str] | None = None,
        asset_type: AssetType | None = None,
        taken_after: datetime | None = None,
        taken_before: datetime | None = None,
        updated_after: datetime | None = None,
        page: int = 1,
        size: int = 100,
        ocr: str | None = None,
        camera_model: str | None = None,
    ) -> MetadataSearchResult:
        return await self.search.search_metadata(
            person_ids=person_ids,
            asset_type=asset_type,
            taken_after=taken_after,
            taken_before=taken_before,
            updated_after=updated_after,
            page=page,
            size=size,
            ocr=ocr,
            camera_model=camera_model,
        )

    async def get_videos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return await self.search.get_videos_for_date_range(date_range, progress_callback)

    async def get_videos_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return await self.search.get_videos_for_person_and_date_range(
            person_id, date_range, progress_callback
        )

    async def get_videos_for_all_persons(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return await self.search.get_videos_for_all_persons(
            person_ids, date_range, progress_callback
        )

    async def get_live_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        return await self.search.get_live_photos_for_date_range(
            date_range, progress_callback, person_id=person_id, person_ids=person_ids
        )

    async def get_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        return await self.search.get_photos_for_date_range(
            date_range, progress_callback, person_id=person_id, person_ids=person_ids
        )

    async def get_assets_for_album(
        self,
        album_id: str,
        *,
        asset_type: AssetType,
        limit: int | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return await self.search.get_assets_for_album(
            album_id, asset_type=asset_type, limit=limit, progress_callback=progress_callback
        )

    async def list_albums(self) -> list[AlbumRef]:
        return await self.albums.list_albums()

    async def resolve_album(self, name_or_id: str) -> AlbumRef:
        return await self.albums.resolve_album(name_or_id)

    async def album_holding_most(self, asset_ids: Sequence[str], *, scope: FilmScope) -> str | None:
        return await self.albums.album_holding_most(asset_ids, scope=scope)

    async def list_album_assets(self, album_id: str) -> list[dict]:
        return await self.albums.list_album_assets(album_id)

    async def get_time_buckets(self, **kwargs) -> list[TimeBucket]:
        return await self.search.get_time_buckets(**kwargs)

    async def get_available_years(self, person_id: str | None = None) -> list[int]:
        return await self.search.get_available_years(person_id)

    # ---- Delegate to AllAssetsService ----

    async def get_assets_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        return await self.all_assets.get_assets_for_date_range(date_range, progress_callback)

    async def get_assets_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        return await self.all_assets.get_assets_for_person_and_date_range(
            person_id, date_range, progress_callback
        )

    async def get_assets_for_any_person(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        return await self.all_assets.get_assets_for_any_person(
            person_ids, date_range, progress_callback
        )

    # ---- Delegate to AssetService ----

    async def get_asset(self, asset_id: str) -> Asset:
        return await self.assets.get_asset(asset_id)

    async def get_stacks(self) -> list[Stack]:
        return await self.assets.get_stacks()

    async def create_stack(self, asset_ids: Sequence[str]) -> str:
        return await self.assets.create_stack(asset_ids)

    async def get_duplicate_groups(self) -> list[tuple[str, ...]]:
        return await self.assets.get_duplicate_groups()

    async def get_asset_faces(self, asset_id: str) -> list[AssetFace]:
        return await self.assets.get_asset_faces(asset_id)

    async def get_asset_ocr_text(self, asset_id: str) -> str | None:
        return await self.assets.get_asset_ocr_text(asset_id)

    async def get_asset_edits(self, asset_id: str) -> list[dict[str, Any]]:
        return await self.assets.get_asset_edits(asset_id)

    async def get_asset_thumbnail(
        self, asset_id: str, size: str = "preview", *, edited: bool = False
    ) -> bytes:
        return await self.assets.get_asset_thumbnail(asset_id, size, edited=edited)

    def get_video_playback_url(self, asset_id: str) -> str:
        return self.assets.get_video_playback_url(asset_id)

    def get_video_original_url(self, asset_id: str) -> str:
        return self.assets.get_video_original_url(asset_id)

    async def get_video_playback(self, asset_id: str) -> bytes:
        return await self.assets.get_video_playback(asset_id)

    async def download_playback(self, asset_id: str, output_path: Path) -> Path:
        return await self.assets.download_playback(asset_id, output_path)

    async def get_video_playback_range(
        self, asset_id: str, start: int, length: int
    ) -> tuple[bytes, int]:
        return await self.assets.get_video_playback_range(asset_id, start, length)

    async def download_asset(
        self,
        asset_id: str,
        output_path: Path,
        *,
        expected_size_bytes: int | None = None,
        edited: bool = False,
    ) -> Path:
        return await self.assets.download_asset(
            asset_id, output_path, expected_size_bytes=expected_size_bytes, edited=edited
        )

    # ---- Delegate to PersonService ----

    async def get_all_people(self, with_hidden: bool = False) -> list[Person]:
        return await self.people.get_all_people(with_hidden)

    async def get_person(self, person_id: str) -> Person:
        return await self.people.get_person(person_id)

    async def get_person_by_name(self, name: str) -> Person | None:
        return await self.people.get_person_by_name(name)

    async def search_places(self, name: str) -> list[Place]:
        return await self.search.search_places(name)

    async def search_people_by_name(self, name: str) -> list[Person]:
        return await self.people.search_people_by_name(name)

    # ---- Delegate to AlbumService ----

    async def get_albums(self) -> list[dict]:
        return await self.albums.get_albums()

    async def find_album_by_name(self, name: str) -> str | None:
        return await self.albums.find_album_by_name(name)

    async def upload_asset(self, file_path: Path, *, captured_at: datetime | None = None) -> str:
        return await self.albums.upload_asset(file_path, captured_at=captured_at)

    async def create_album(self, name: str, description: str | None = None) -> str:
        return await self.albums.create_album(name, description)

    async def add_assets_to_album(self, album_id: str, asset_ids: list[str]) -> list[dict]:
        return await self.albums.add_assets_to_album(album_id, asset_ids)

    async def upload_memory(
        self,
        video_path: Path,
        album_name: str | None = None,
        *,
        captured_at: datetime | None = None,
        label: FilmLabel | None = None,
    ) -> dict[str, Any]:
        return await self.albums.upload_memory(
            video_path, album_name, captured_at=captured_at, label=label
        )

    async def relabel_film(
        self, asset_id: str, label: FilmLabel, *, waits: UploadWaits = UploadWaits()
    ) -> RelabelOutcome:
        return await self.film_relabeler.relabel(asset_id, label, waits=waits)


# Re-export SyncImmichClient — bottom import avoids circular dependency
from immich_memories.api.sync_client import SyncImmichClient  # noqa: E402

__all__ = [
    "ImmichAPIError",
    "ImmichAuthError",
    "ImmichClient",
    "ImmichNotFoundError",
    "SyncImmichClient",
]
