"""What one run has read of Immich's timeline, so no stretch of it is read twice (#2711).

A run asks for overlapping windows: a sentence's whole period to see what is unprepared, then
the days its pictures span, each from its own bounds. A window already read answers any window
inside it, and one that sticks out reads only the part that does. The answers are the ones
Immich would give: the same bounds are applied to the pictures held. Only metadata is kept,
for the life of the client that owns this.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from immich_memories.api.models import Asset
from immich_memories.api.search_service import FURTHEST_ZONE
from immich_memories.timeperiod import DateRange, within

# A picture's own clock (`Asset.local_taken_at`) is always less than a day from its instant.
_CLOCKS_AGREE_WITHIN = timedelta(days=1)

WindowRead = Callable[[DateRange], list[Asset]]


@dataclass(frozen=True)
class _Stretch:
    """A window read from Immich, oldest picture first."""

    window: DateRange
    assets: list[Asset]


class RememberedWindows:
    """The windows of one kind of picture a client has read, answering what they cover."""

    def __init__(self) -> None:
        self._stretches: list[_Stretch] = []

    def read(self, window: DateRange, fetch: WindowRead) -> list[Asset]:
        """The window's pictures, asking `fetch` only for what no read has covered."""
        for stretch in self._stretches:
            if stretch.window == window:
                return stretch.assets.copy()
        held = max(
            (
                (core, stretch)
                for stretch in self._stretches
                if (core := _shared(window, stretch.window)) is not None
            ),
            key=lambda pair: pair[0].end - pair[0].start,
            default=None,
        )
        assets = fetch(window) if held is None else _completed(window, *held, fetch)
        self._stretches.append(_Stretch(window, assets))
        return assets.copy()


def _completed(
    window: DateRange, core: DateRange, stretch: _Stretch, fetch: WindowRead
) -> list[Asset]:
    """The window from a stretch holding its `core`, plus the edges that stick out of it."""
    by_id = {asset.id: asset for asset in stretch.assets if _lists(window, asset)}
    edges = []
    if window.start < core.start:
        edges.append(DateRange(window.start, core.start))
    if core.end < window.end:
        edges.append(DateRange(core.end, window.end))
    for edge in edges:
        for asset in fetch(edge):
            by_id.setdefault(asset.id, asset)
    return sorted(by_id.values(), key=lambda asset: asset.file_created_at)


def _shared(window: DateRange, held: DateRange) -> DateRange | None:
    """The part of `window` that `held` is sure to have read, in `window`'s own terms."""
    start = max(window.start, _in_terms_of(window.start, held.start, _CLOCKS_AGREE_WITHIN))
    end = min(window.end, _in_terms_of(window.end, held.end, -_CLOCKS_AGREE_WITHIN))
    return DateRange(start, end) if start < end else None


def _in_terms_of(bound: datetime, held: datetime, inward: timedelta) -> datetime:
    """`held` written as `bound` is, moved inwards when a wall clock meets an instant."""
    if (bound.tzinfo is None) == (held.tzinfo is None):
        return held
    if bound.tzinfo is None:
        return held.astimezone(UTC).replace(tzinfo=None) + inward
    return held.replace(tzinfo=UTC) + inward


def _lists(window: DateRange, asset: Asset) -> bool:
    """Whether Immich's search over `window` returns this picture (`SearchService`)."""
    after = window.start if window.start.tzinfo is None else None
    before = window.end if window.end.tzinfo is None else None
    if not within(asset.local_taken_at, after, before):
        return False
    taken = asset.file_created_at
    taken = taken if taken.tzinfo is not None else taken.replace(tzinfo=UTC)
    starts = window.start if after is None else after.replace(tzinfo=UTC) - FURTHEST_ZONE
    ends = window.end if before is None else before.replace(tzinfo=UTC) + FURTHEST_ZONE
    return starts <= taken <= ends
