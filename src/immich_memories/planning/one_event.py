"""Whether a film is about one event: the one answer its length and its groups go by."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date


def is_one_event(memory_type: str | None, days: Collection[date]) -> bool:
    """A special day, or an album of one day or of two days in a row.

    A short trip kept as an album never gets here: it is filmed as a trip
    (`analysis.sources.album_trip`).
    """
    if memory_type == "special_day":
        return True
    return memory_type == "album" and bool(days) and (max(days) - min(days)).days <= 1
