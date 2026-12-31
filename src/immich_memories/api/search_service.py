"""Search, video query, and time bucket API service."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from immich_memories.api.models import (
    Asset,
    AssetType,
    MetadataSearchResult,
    Place,
    TimeBucket,
)
from immich_memories.api.video_clock import with_page_clocks_set
from immich_memories.timeperiod import within

if TYPE_CHECKING:
    from immich_memories.timeperiod import DateRange

RequestFn = Callable[..., Any]

# Immich caps search page size at 1000; album fetches are bounded by asset count, not pages.
_ALBUM_PAGE_SIZE = 1000
# Complete date-range reads use the same supported metadata page size.
_DATE_RANGE_PAGE_SIZE = 1000


# Immich filters takenAfter/takenBefore on the UTC instant, but a date or a naive bound is a
# calendar time on the picture's own clock, the one Immich's timeline files it under (#2355).
# Every zone is within 14 h of UTC, so a calendar window is asked for 14 h wider each side and
# the pictures whose own clock falls outside it are dropped.
FURTHEST_ZONE = timedelta(hours=14)


def _calendar_bound(value: date | datetime | None, *, end: bool) -> datetime | None:
    """The wall-clock time a date or naive bound names; None for an aware instant."""
    if value is None or (isinstance(value, datetime) and value.tzinfo is not None):
        return None
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, time.max if end else time.min)


def _api_datetime(value: date | datetime, *, inclusive_end: bool = False) -> str:
    """Serialize a date boundary or datetime with an explicit UTC offset."""
    if not isinstance(value, datetime):
        boundary = time.max if inclusive_end else time.min
        return datetime.combine(value, boundary, tzinfo=UTC).isoformat()
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value.isoformat()


async def _assets_holding_every_person(
    fetch_for_person: Callable[[str], Awaitable[list[Asset]]],
    person_ids: list[str],
) -> list[Asset]:
    """Assets that contain every one of the given people, oldest first.

    Immich's metadata search answers one person at a time, so co-occurrence is
    an intersection of per-person results rather than a single query.
    """
    per_person: list[set[str]] = []
    by_id: dict[str, Asset] = {}
    for person_id in person_ids:
        assets = await fetch_for_person(person_id)
        per_person.append({a.id for a in assets})
        by_id.update({a.id: a for a in assets})

    common = set.intersection(*per_person) if per_person else set()
    result = [by_id[asset_id] for asset_id in common]
    result.sort(key=lambda a: a.file_created_at)
    return result


class SearchService:
    """Search, video query, and time bucket operations against the Immich API."""

    def __init__(self, request_fn: RequestFn) -> None:
        self._request = request_fn

    async def search_metadata(
        self,
        person_ids: list[str] | None = None,
        album_ids: list[str] | None = None,
        asset_type: AssetType | None = None,
        taken_after: date | datetime | None = None,
        taken_before: date | datetime | None = None,
        updated_after: date | datetime | None = None,
        page: int = 1,
        size: int = 100,
        ocr: str | None = None,
        oldest_first: bool = False,
    ) -> MetadataSearchResult:
        """Search assets by metadata; `ocr` keeps those whose recognised text holds it.
        The newest come first."""
        payload: dict = {
            "page": page,
            "size": size,
            "withExif": True,
            "withPeople": True,
        }

        if person_ids:
            payload["personIds"] = person_ids
        if album_ids:
            payload["albumIds"] = album_ids
        if asset_type:
            payload["type"] = asset_type.value
        after_clock = _calendar_bound(taken_after, end=False)
        before_clock = _calendar_bound(taken_before, end=True)
        if taken_after:
            padded = None if after_clock is None else after_clock - FURTHEST_ZONE
            payload["takenAfter"] = _api_datetime(padded or taken_after)
        if taken_before:
            padded = None if before_clock is None else before_clock + FURTHEST_ZONE
            payload["takenBefore"] = _api_datetime(padded or taken_before, inclusive_end=True)
        if updated_after:
            payload["updatedAfter"] = _api_datetime(updated_after)
        order = "asc" if oldest_first else None
        payload |= {name: said for name, said in (("ocr", ocr), ("order", order)) if said}

        data = await self._request("POST", "/search/metadata", json=payload)
        # Before the window below, which reads the local time.
        data = await with_page_clocks_set(self._request, data)
        result = MetadataSearchResult(**data)
        if after_clock is not None or before_clock is not None:
            # The page keeps Immich's paging; only the margin's pictures leave it.
            result.assets.items = [
                asset
                for asset in result.assets.items
                if within(asset.local_taken_at, after_clock, before_clock)
            ]
        return result

    async def search_places(self, name: str) -> list[Place]:
        """Places whose name looks like this one, from Immich's own list: nothing is asked of
        the internet."""
        rows = await self._request("GET", "/search/places", params={"name": name})
        return [Place(**row) for row in rows] if isinstance(rows, list) else []

    async def count_assets_with_people(
        self,
        person_ids: Sequence[str],
        taken_after: datetime | None = None,
        taken_before: datetime | None = None,
        *,
        owner_id: str | None = None,
    ) -> int:
        """How many assets hold every one of these people, optionally taken within a window.

        The statistics endpoint answers with a number instead of the assets, so
        the people graph can ask about a thousand pairs in seconds rather than
        paging two libraries' worth of results per pair. An explicit owner needs
        metadata pages: statistics also counts visible partners and has no owner filter.
        """
        if owner_id is not None:
            return await self._count_owned_people(person_ids, owner_id, taken_after, taken_before)
        payload: dict[str, Any] = {"personIds": list(person_ids)}
        if taken_after:
            payload["takenAfter"] = _api_datetime(taken_after)
        if taken_before:
            payload["takenBefore"] = _api_datetime(taken_before, inclusive_end=True)
        data = await self._request("POST", "/search/statistics", json=payload)
        return data.get("total", 0) if isinstance(data, dict) else 0

    async def _count_owned_people(
        self,
        person_ids: Sequence[str],
        owner_id: str,
        taken_after: datetime | None,
        taken_before: datetime | None,
    ) -> int:
        owned: set[str] = set()
        page = 1
        while True:
            result = await self.search_metadata(
                person_ids=list(person_ids),
                taken_after=taken_after,
                taken_before=taken_before,
                page=page,
                size=_DATE_RANGE_PAGE_SIZE,
            )
            owned.update(asset.id for asset in result.assets.items if asset.owner_id == owner_id)
            if not result.next_page:
                return len(owned)
            page = int(result.next_page)

    async def get_assets_for_album(
        self,
        album_id: str,
        *,
        asset_type: AssetType,
        limit: int | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        """Fetch an album's assets of one type, newest first, bounded by ``limit``.

        Smart albums ('Récentes', 'Favorites') reach tens of thousands of assets —
        ~9 KB of resident metadata each — so paging stops at ``limit`` rather than
        materialising the whole album. Immich orders newest-first, so a truncated
        album keeps its most recent assets.
        """
        all_assets: list[Asset] = []
        page = 1

        while True:
            result = await self.search_metadata(
                album_ids=[album_id],
                asset_type=asset_type,
                page=page,
                size=_ALBUM_PAGE_SIZE,
            )
            all_assets.extend(result.all_assets)

            if progress_callback:
                progress_callback(len(all_assets), None)

            if limit is not None and len(all_assets) >= limit:
                del all_assets[limit:]
                break
            if not result.next_page:
                break
            page += 1

        return all_assets

    async def get_videos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        """Get all videos within a date range."""
        all_assets: list[Asset] = []
        page = 1

        while True:
            result = await self.search_metadata(
                asset_type=AssetType.VIDEO,
                taken_after=date_range.start,
                taken_before=date_range.end,
                page=page,
                size=_DATE_RANGE_PAGE_SIZE,
            )

            assets = result.all_assets
            all_assets.extend(assets)

            if progress_callback:
                progress_callback(len(all_assets), None)

            if not result.next_page:
                break

            page += 1

        all_assets.sort(key=lambda a: a.file_created_at)
        return all_assets

    async def get_videos_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        """Get all videos for a specific person within a date range."""
        all_assets: list[Asset] = []
        page = 1

        while True:
            result = await self.search_metadata(
                person_ids=[person_id],
                asset_type=AssetType.VIDEO,
                taken_after=date_range.start,
                taken_before=date_range.end,
                page=page,
                size=_DATE_RANGE_PAGE_SIZE,
            )

            assets = result.all_assets
            all_assets.extend(assets)

            if progress_callback:
                progress_callback(len(all_assets), None)

            if not result.next_page:
                break

            page += 1

        all_assets.sort(key=lambda a: a.file_created_at)
        return all_assets

    async def get_videos_for_all_persons(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[Asset]:
        """Get videos containing ALL specified people (AND/intersection)."""
        if not person_ids:
            return []
        return await _assets_holding_every_person(
            lambda person_id: self.get_videos_for_person_and_date_range(
                person_id, date_range, progress_callback
            ),
            person_ids,
        )

    async def _get_live_photos_single_person(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
    ) -> list[Asset]:
        """Get Live Photo assets for a single person (or no person filter)."""
        query_person_ids = [person_id] if person_id else None
        all_assets: list[Asset] = []
        page = 1

        while True:
            result = await self.search_metadata(
                person_ids=query_person_ids,
                asset_type=AssetType.IMAGE,
                taken_after=date_range.start,
                taken_before=date_range.end,
                page=page,
                size=100,
            )
            for asset in result.all_assets:
                if asset.is_live_photo:
                    all_assets.append(asset)
            if progress_callback:
                progress_callback(len(all_assets), None)
            if not result.next_page:
                break
            page += 1

        all_assets.sort(key=lambda a: a.file_created_at)
        return all_assets

    async def get_live_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        """Get Live Photo IMAGE assets, optionally filtered by person(s)."""
        if person_ids:
            return await _assets_holding_every_person(
                lambda pid: self._get_live_photos_single_person(date_range, progress_callback, pid),
                person_ids,
            )

        return await self._get_live_photos_single_person(date_range, progress_callback, person_id)

    async def get_photos_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
        person_ids: list[str] | None = None,
    ) -> list[Asset]:
        """Every photograph in the range, by person(s) if given.

        Live Photo stills are photographs and are included. They used to be
        dropped here and fetched again as clips for a pool of their own, which
        hid most of the library from selection: on a real month 17 of 18
        favourites are Live Photos. Whether a burst is worth showing as motion
        is a rendering question, asked later, about an asset that has already
        won its place.

        Several people means the photos holding all of them, matching how
        videos answer the same question.
        """
        if person_ids:
            return await _assets_holding_every_person(
                lambda pid: self._get_photos_single_person(date_range, progress_callback, pid),
                person_ids,
            )

        return await self._get_photos_single_person(date_range, progress_callback, person_id)

    async def _get_photos_single_person(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int], None] | None = None,
        person_id: str | None = None,
    ) -> list[Asset]:
        query_person_ids = [person_id] if person_id else None
        all_assets: list[Asset] = []
        page = 1

        while True:
            result = await self.search_metadata(
                person_ids=query_person_ids,
                asset_type=AssetType.IMAGE,
                taken_after=date_range.start,
                taken_before=date_range.end,
                page=page,
                size=_DATE_RANGE_PAGE_SIZE,
            )
            all_assets.extend(result.all_assets)
            if progress_callback:
                progress_callback(len(all_assets), None)
            if not result.next_page:
                break
            page += 1

        all_assets.sort(key=lambda a: a.file_created_at)
        return all_assets

    async def get_time_buckets(self, person_id: str | None = None) -> list[TimeBucket]:
        """The library's month buckets, optionally one person's.

        Immich's timeline has neither a bucket size nor a media type: every supported
        release answers months of every asset and silently drops either parameter, so
        neither is sent.
        """
        params: dict = {}
        if person_id:
            params["personId"] = person_id

        data = await self._request("GET", "/timeline/buckets", params=params)
        return [TimeBucket(**b) for b in data]

    async def get_available_years(self, person_id: str | None = None) -> list[int]:
        """The years the library holds any picture or video in, newest first.

        One timeline call. It asks for no media type: the timeline answers every asset
        whatever type is asked of it (#2354).
        """
        buckets = await self.get_time_buckets(person_id=person_id)

        years = set()
        for bucket in buckets:
            try:
                dt = datetime.fromisoformat(bucket.time_bucket)
                years.add(dt.year)
            except (ValueError, AttributeError):
                continue
        return sorted(years, reverse=True)
