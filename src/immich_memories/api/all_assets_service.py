"""Asset-type-agnostic query service.

Fetches ALL asset types (photos, videos, live photos) without filtering
by type. Used for trip detection where GPS data from any asset type is
valuable -- especially for pre-2018 trips that only have photos.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from immich_memories.api.models import Asset
from immich_memories.api.search_service import SearchService, assets_in_range

if TYPE_CHECKING:
    from immich_memories.timeperiod import DateRange


class AllAssetsService:
    """Asset-type-agnostic queries, delegating search to SearchService."""

    def __init__(self, search: SearchService) -> None:
        self._search = search

    async def get_assets_for_date_range(
        self,
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        """Get ALL assets (photos, videos, live photos) within a date range."""
        return await assets_in_range(
            self._search,
            date_range,
            progress_callback,
            asset_type=None,
            size=100,
        )

    async def get_assets_for_person_and_date_range(
        self,
        person_id: str,
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        """Get ALL assets for a specific person within a date range."""
        return await assets_in_range(
            self._search,
            date_range,
            progress_callback,
            asset_type=None,
            size=100,
            person_ids=[person_id],
        )

    async def get_assets_for_any_person(
        self,
        person_ids: list[str],
        date_range: DateRange,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> list[Asset]:
        """Get ALL assets containing ANY of the specified people (OR/union)."""
        if not person_ids:
            return []

        seen: dict[str, Asset] = {}
        for person_id in person_ids:
            assets = await self.get_assets_for_person_and_date_range(
                person_id=person_id,
                date_range=date_range,
                progress_callback=progress_callback,
            )
            for asset in assets:
                if asset.id not in seen:
                    seen[asset.id] = asset

        result = list(seen.values())
        result.sort(key=lambda a: a.file_created_at)
        return result
