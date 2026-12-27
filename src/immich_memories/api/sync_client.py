"""Synchronous wrapper for ImmichClient."""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.api.album_refs import AlbumRef, FilmScope
from immich_memories.api.compatibility import ResolvedApiVersion
from immich_memories.api.film_label import FilmLabel
from immich_memories.api.film_relabel import RelabelOutcome
from immich_memories.api.models import (
    Asset,
    AssetFace,
    AssetType,
    MetadataSearchResult,
    PeopleAccess,
    Person,
    Place,
    ServerInfo,
    Stack,
    TimeBucket,
    UserInfo,
)
from immich_memories.api.permissions import ApiKeyCapabilities
from immich_memories.api.remembered_windows import RememberedWindows
from immich_memories.api.upload_fields import UploadWaits

if TYPE_CHECKING:
    from datetime import datetime

    from immich_memories.api.outage import OutageWatch
    from immich_memories.timeperiod import DateRange


class SyncImmichClient:
    """Synchronous wrapper for ImmichClient."""

    def __init__(self, *args, **kwargs):
        from immich_memories.api.immich import ImmichClient

        self._async_client = ImmichClient(*args, **kwargs)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_lock = threading.Lock()
        self._windows: dict[tuple[Any, ...], RememberedWindows] | None = None
        self._rosters: dict[bool, list[Person]] = {}

    @property
    def base_url(self) -> str:
        return self._async_client.base_url

    @property
    def api_key(self) -> str:
        return self._async_client.api_key

    @property
    def timeout(self) -> float:
        return self._async_client.timeout

    def _drive(self, coro):
        """Drive one coroutine on this wrapper's own loop.

        Keeping one loop for the wrapper's whole life lets httpx's AsyncClient
        reuse TCP connections across calls. A loop runs one caller at a time, so
        callers on other threads (a pool reading audio spans) wait their turn.
        """
        with self._loop_lock:
            if self._loop is None or self._loop.is_closed():
                self._loop = asyncio.new_event_loop()
            return self._loop.run_until_complete(coro)

    def _run(self, coro):
        """Run an async coroutine synchronously, even under a running loop.

        Playwright's sync API pumps its loop from a greenlet on the calling
        thread, so asyncio reports a running loop for the rest of the session
        even between browser calls. Handing our own loop to a worker thread is
        the only way to stay callable from there.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return self._drive(coro)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(self._drive, coro).result()

    def remember_windows(self) -> None:
        """Read each stretch of Immich's timeline, and its people list, once for this client's life.

        For a client that serves one run: discovery and the editor read the same windows,
        a sentence's request reads its period and then the days inside it, and nothing the
        run reads can change in between (#2711). A long-lived client must not call this, or
        it would keep answering with what a window held when first read.
        """
        if self._windows is None:
            self._windows = {}

    def _window(
        self,
        kind: tuple[Any, ...],
        date_range: DateRange,
        read: Callable[[DateRange], list[Asset]],
    ) -> list[Asset]:
        if self._windows is None:
            return read(date_range)
        return self._windows.setdefault(kind, RememberedWindows()).read(date_range, read)

    @property
    def outage_watch(self) -> OutageWatch | None:
        return self._async_client.outage_watch

    def ride_out_outages(self, watch: OutageWatch | None) -> None:
        """Wait on ``watch`` when Immich goes away, on this client and its later siblings.

        For a client that serves one run. None goes back to failing after a request's own
        retries, which is what a page or a check wants.
        """
        self._async_client.ride_out_outages(watch)

    def sibling(self) -> SyncImmichClient:
        """A client for another thread: the same server, key and API version, its own
        connections and loop, so the two never queue behind each other."""
        sibling = SyncImmichClient(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout,
            api_version=self._async_client.api_version_policy,
        )
        sibling.ride_out_outages(self.outage_watch)
        return sibling

    def close(self) -> None:
        """Close the client and its event loop."""
        try:
            self._run(self._async_client.close())
        finally:
            with self._loop_lock:
                if self._loop is not None and not self._loop.is_closed():
                    self._loop.close()

    def __enter__(self) -> SyncImmichClient:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: object,
    ) -> None:
        self.close()

    def get_key_capabilities(self) -> ApiKeyCapabilities:
        """Return this key's cached rights using Immich's permission-free introspection route."""
        return self._run(self._async_client.get_key_capabilities())

    def require_read_permissions(self) -> None:
        """Refuse a cut whose key cannot read all required source material."""
        return self._run(self._async_client.require_read_permissions())

    def validate_connection(self) -> bool:
        return self._run(self._async_client.validate_connection())

    def get_server_info(self) -> ServerInfo:
        return self._run(self._async_client.get_server_info())

    def get_api_version(self, *, retry: bool = True) -> ResolvedApiVersion:
        """Return the API major version selected by the asynchronous client."""
        return self._run(self._async_client.get_api_version(retry=retry))

    def get_current_user(self) -> UserInfo:
        return self._run(self._async_client.get_current_user())

    def get_all_people(self, with_hidden: bool = False) -> list[Person]:
        if self._windows is None:
            return self._run(self._async_client.get_all_people(with_hidden))
        if with_hidden not in self._rosters:
            self._rosters[with_hidden] = self._run(self._async_client.get_all_people(with_hidden))
        return self._rosters[with_hidden].copy()

    def get_people_access(self) -> list[PeopleAccess]:
        """Read the 3.3 people grants after native capability discovery."""
        return self._run(self._async_client.people.get_people_access())

    def get_person(self, person_id: str) -> Person:
        return self._run(self._async_client.get_person(person_id))

    def get_person_by_name(self, name: str) -> Person | None:
        return self._run(self._async_client.get_person_by_name(name))

    def search_places(self, name: str) -> list[Place]:
        return self._run(self._async_client.search_places(name))

    def search_people_by_name(self, name: str) -> list[Person]:
        """People whose name Immich's person search matches (`PersonService`)."""
        return self._run(self._async_client.search_people_by_name(name))

    def get_person_asset_count(self, person_id: str) -> int:
        return self._run(self._async_client.people.get_person_asset_count(person_id))

    def get_person_thumbnail(self, person_id: str) -> bytes:
        return self._run(self._async_client.people.get_person_thumbnail(person_id))

    def get_asset(self, asset_id: str) -> Asset:
        return self._run(self._async_client.get_asset(asset_id))

    def get_stacks(self) -> list[Stack]:
        return self._run(self._async_client.get_stacks())

    def create_stack(self, asset_ids: Sequence[str]) -> str:
        return self._run(self._async_client.create_stack(asset_ids))

    def get_duplicate_groups(self) -> list[tuple[str, ...]]:
        return self._run(self._async_client.get_duplicate_groups())

    def get_asset_faces(self, asset_id: str) -> list[AssetFace]:
        return self._run(self._async_client.get_asset_faces(asset_id))

    def get_asset_ocr_text(self, asset_id: str) -> str | None:
        return self._run(self._async_client.get_asset_ocr_text(asset_id))

    def get_asset_edits(self, asset_id: str) -> list[dict[str, Any]]:
        return self._run(self._async_client.get_asset_edits(asset_id))

    def get_asset_thumbnail(
        self, asset_id: str, size: str = "preview", *, edited: bool = False
    ) -> bytes:
        return self._run(self._async_client.get_asset_thumbnail(asset_id, size, edited=edited))

    def get_video_playback_url(self, asset_id: str) -> str:
        return self._async_client.get_video_playback_url(asset_id)

    def get_video_original_url(self, asset_id: str) -> str:
        return self._async_client.get_video_original_url(asset_id)

    def get_video_playback(self, asset_id: str) -> bytes:
        return self._run(self._async_client.get_video_playback(asset_id))

    def download_playback(self, asset_id: str, output_path: Path) -> Path:
        return self._run(self._async_client.download_playback(asset_id, output_path))

    def get_video_playback_range(self, asset_id: str, start: int, length: int) -> tuple[bytes, int]:
        return self._run(self._async_client.get_video_playback_range(asset_id, start, length))

    def download_asset(
        self,
        asset_id: str,
        output_path: Path,
        *,
        expected_size_bytes: int | None = None,
        edited: bool = False,
    ) -> Path:
        return self._run(
            self._async_client.download_asset(
                asset_id, output_path, expected_size_bytes=expected_size_bytes, edited=edited
            )
        )

    def search_metadata(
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
        return self._run(
            self._async_client.search_metadata(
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
        )

    def generated_asset_ids(self, within: Sequence[DateRange] | None = None) -> frozenset[str]:
        return self._run(self._async_client.generated_asset_ids(within))

    def count_assets_with_people(
        self,
        person_ids: Sequence[str],
        taken_after: datetime | None = None,
        taken_before: datetime | None = None,
        *,
        owner_id: str | None = None,
    ) -> int:
        return self._run(
            self._async_client.search.count_assets_with_people(
                person_ids, taken_after=taken_after, taken_before=taken_before, owner_id=owner_id
            )
        )

    def get_time_buckets(self, **kwargs) -> list[TimeBucket]:
        return self._run(self._async_client.get_time_buckets(**kwargs))

    def get_available_years(self, person_id: str | None = None) -> list[int]:
        return self._run(self._async_client.get_available_years(person_id))

    def get_videos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        def read(window: DateRange) -> list[Asset]:
            return self._run(
                self._async_client.get_videos_for_date_range(window, progress_callback)
            )

        if progress_callback is not None:
            return read(date_range)
        return self._window(("videos",), date_range, read)

    def get_assets_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_assets_for_date_range(date_range, progress_callback)
        )

    def get_videos_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_videos_for_person_and_date_range(
                person_id, date_range, progress_callback
            )
        )

    def get_live_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_live_photos_for_date_range(
                date_range,
                progress_callback,
                person_id=person_id,
                person_ids=person_ids,
            )
        )

    def get_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        def read(window: DateRange) -> list[Asset]:
            return self._run(
                self._async_client.get_photos_for_date_range(
                    window, progress_callback, person_id=person_id, person_ids=person_ids
                )
            )

        if progress_callback is not None:
            return read(date_range)
        return self._window(("photos", person_id, tuple(person_ids or ())), date_range, read)

    def get_assets_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_assets_for_person_and_date_range(
                person_id, date_range, progress_callback
            )
        )

    def get_assets_for_any_person(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_assets_for_any_person(person_ids, date_range, progress_callback)
        )

    def get_videos_for_all_persons(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_videos_for_all_persons(person_ids, date_range, progress_callback)
        )

    def upload_asset(self, file_path: Path, *, captured_at: datetime | None = None) -> str:
        return self._run(self._async_client.upload_asset(file_path, captured_at=captured_at))

    def get_assets_for_album(
        self,
        album_id: str,
        *,
        asset_type: AssetType,
        limit: int | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        return self._run(
            self._async_client.get_assets_for_album(
                album_id, asset_type=asset_type, limit=limit, progress_callback=progress_callback
            )
        )

    def list_albums(self) -> list[AlbumRef]:
        return self._run(self._async_client.list_albums())

    def get_albums(self) -> list[dict]:
        """Every album the key sees, raw: who owns it and whether it is shared are not in `AlbumRef`."""
        return self._run(self._async_client.albums.get_albums())

    def resolve_album(self, name_or_id: str) -> AlbumRef:
        return self._run(self._async_client.resolve_album(name_or_id))

    def album_holding_most(self, asset_ids: Sequence[str], *, scope: FilmScope) -> str | None:
        return self._run(self._async_client.album_holding_most(asset_ids, scope=scope))

    def list_album_assets(self, album_id: str) -> list[dict]:
        return self._run(self._async_client.list_album_assets(album_id))

    def create_album(self, name: str, description: str | None = None) -> str:
        return self._run(self._async_client.create_album(name, description))

    def add_assets_to_album(self, album_id: str, asset_ids: list[str]) -> list[dict]:
        return self._run(self._async_client.add_assets_to_album(album_id, asset_ids))

    def upload_memory(
        self,
        video_path: Path,
        album_name: str | None = None,
        *,
        captured_at: datetime | None = None,
        label: FilmLabel | None = None,
    ) -> dict[str, Any]:
        return self._run(
            self._async_client.upload_memory(
                video_path, album_name, captured_at=captured_at, label=label
            )
        )

    def relabel_film(
        self, asset_id: str, label: FilmLabel, *, waits: UploadWaits = UploadWaits()
    ) -> RelabelOutcome:
        return self._run(self._async_client.relabel_film(asset_id, label, waits=waits))
