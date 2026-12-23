"""How many pictures of a catalogued day a film may use today.

The catalogue keeps the count its scan made, which can be years old and never asked what Immich
shows on the timeline: it counted Live Photo video halves, hidden and archived files. A film
refuses those, and pictures that were forwarded, before it chooses anything. A suggestion counts
the day again by the film's own rules, so it never promises pictures the film then leaves out.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.corpus.name_filter import (
    live_photo_component_ids,
    not_on_the_timeline,
    owned_by,
)
from immich_memories.analysis.corpus.picture_copies import picture_copies
from immich_memories.analysis.corpus.validation import film_may_use
from immich_memories.automation.candidates import guarded_detector
from immich_memories.automation.catalogue import entries_from, load_catalogue, scope_of
from immich_memories.automation.season_holiday_detectors import holiday_film_days
from immich_memories.automation.special_day_detector import SpecialDayDetector, SpecialDayDue
from immich_memories.memory_types.date_builders import build_special_day

if TYPE_CHECKING:
    from immich_memories.automation.special_day_scan import DiscoveredDay
    from immich_memories.config.loader import Config
    from immich_memories.db import Store


def catalogued_days(store: Store) -> list[DiscoveredDay]:
    """The catalogue's days; none when it cannot be read, which its detector then reports."""
    return guarded_detector("special day", [], lambda: entries_from(load_catalogue(store)), [])


def due_special_days(
    catalogue: list[DiscoveredDay], today: date, generated_keys: Collection[str]
) -> list[SpecialDayDue]:
    """The catalogued days with an unfilmed anniversary near today."""
    return guarded_detector(
        "special day",
        [],
        lambda: SpecialDayDetector().due(catalogue, today, generated_keys),
        [],
    )


def holidays_around(
    today: date, country: str | None, extra_holidays: Collection[str]
) -> dict[date, str]:
    """The holiday film's own days, by date, in every year a few days from today can fall in."""
    return {
        day: name
        for year in {today.year, (today + timedelta(days=SpecialDayDetector.WINDOW_DAYS)).year}
        for day, (_argument, name) in holiday_film_days(year, country, extra_holidays).items()
    }


def usable_pictures(
    client: Any,
    due: SpecialDayDue,
    owner_id: str | None = None,
    *,
    config: Config,
    catalogue: Collection[DiscoveredDay] = (),
) -> int:
    """The day's pictures the film's source admission keeps, read from the film's own window.

    With ``owner_id``, only that user's own, so one a partner shares is not counted twice.
    """
    entry = due.entry
    scope = scope_of(entry, other_days={other.day for other in catalogue if other.day != entry.day})
    assets = client.get_assets_for_date_range(build_special_day(entry.day, scope.window, scope.run))
    if owner_id:
        assets = owned_by(owner_id, assets)
    halves = live_photo_component_ids(assets)
    allowed = film_may_use(config)
    kept = [
        asset
        for asset in assets
        if asset.id not in halves
        and (not entry.asset_ids or asset.id in entry.asset_ids)
        and not not_on_the_timeline(asset)
        and allowed(asset)
    ]
    return len(kept) - len(picture_copies(a for a in kept if a.original_file_name))
