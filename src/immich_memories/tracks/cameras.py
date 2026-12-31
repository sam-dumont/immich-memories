"""Whether a picture came from a camera this household uses, or from somebody else's.

Nobody lists their cameras. The library knows: a household's camera took pictures on its other
days too, and a photographer at an event delivers a hundred of one morning. How many days is "often"
depends on the library, so a camera is judged by its share of the days there are around the film, and
only of those since it first came: a phone bought yesterday had no part in the ten years before.
With no day since, a familiar camera beside it tells a guest's from a new one. A picture that names
no camera says nothing: it is nobody's evidence, for or against.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient

logger = logging.getLogger(__name__)

# Of the library's other days since it first came, a household's camera took pictures on one in fifty.
_SHARE_OF_DAYS = 0.02
# So many pictures before the film and as many after it say which days and cameras there are.
_AROUND = 1000


class HouseholdCameras:
    """Whose camera is whose, for the pictures of one film.

    `assets` are the film's; `more` gives the library's pictures around them and is asked once, when
    a camera is first in question. When it can't say, nobody is taken for somebody else.
    """

    def __init__(
        self, assets: Iterable[Asset] = (), more: Callable[[], Iterable[Asset]] | None = None
    ) -> None:
        self._assets, self._more = tuple(assets), more
        self._days: dict[str, set[date]] | None = None
        self._every: set[date] = set()

    @classmethod
    def around(cls, assets: Iterable[Asset], client: SyncImmichClient | None) -> HouseholdCameras:
        """The cameras of these pictures, among those of the library before and after them."""
        assets = tuple(assets)
        if client is None or not assets:
            return cls()
        days = [asset.local_taken_at.date() for asset in assets]

        def more() -> Iterable[Asset]:
            before = client.search_metadata(
                taken_before=datetime.combine(min(days) - timedelta(days=1), time.max), size=_AROUND
            )
            after = client.search_metadata(
                taken_after=datetime.combine(max(days) + timedelta(days=1), time.min),
                size=_AROUND,
                oldest_first=True,
            )
            return (*before.all_assets, *after.all_assets)

        return cls(assets, more)

    def is_foreign(self, camera: str | None, day: date) -> bool:
        """Whether this camera, with a picture on this day, is known to be somebody else's."""
        if not camera or self._more is None:
            return False
        if self._days is None:
            self._days = self._look()
        used = self._days.get(camera, {day})
        since = {other for other in self._every if other >= min(used)} - {day}
        if not since:
            return any(day in days and len(days) > 1 for days in self._days.values())
        return len(used - {day}) < _SHARE_OF_DAYS * len(since)

    def is_own(self, camera: str | None, day: date) -> bool:
        """Whether the household used it, as far as anybody can tell: it has a name, at least."""
        return bool(camera) and not self.is_foreign(camera, day)

    def _look(self) -> dict[str, set[date]]:
        days: dict[str, set[date]] = defaultdict(set)
        try:
            for asset in (*self._assets, *(self._more() if self._more else ())):
                self._every.add(day := asset.local_taken_at.date())
                if asset.exif_info and asset.exif_info.model:
                    days[asset.exif_info.model].add(day)
        # WHY: this only adds evidence. Without an answer nobody is taken for a photographer.
        except Exception as error:  # noqa: BLE001
            logger.warning("Cameras were not looked up: %s", type(error).__name__)
            self._more = None
            self._every.clear()
        return days
