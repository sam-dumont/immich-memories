"""No film of a period that has not finished (#3185).

December 2026 is filmed a few days into January 2027: its last pictures need the days
after it to sync. A film asked for sooner is refused, saying the day it becomes possible,
unless the person asking says, for that one film, to make it anyway
(`--allow-unfinished-period`). Automation never says so.

Types whose window is not a period someone picked are left alone: On This Day is about
earlier years, and a trip, an album or a special day is bounded by its own pictures.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta

# Days after a period's last day before its film can be made: time for the last
# pictures to reach Immich. Automation's detectors wait at least this long too.
SETTLE_DAYS = 3

OVERRIDE_FLAG = "--allow-unfinished-period"

OWN_WINDOW_TYPES = frozenset({"on_this_day", "trip", "album", "special_day"})


def _day(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


def filmable_from(end: date | datetime) -> date:
    """The first day a film of a period ending on ``end`` can be made."""
    return _day(end) + timedelta(days=SETTLE_DAYS)


def is_finished(end: date | datetime, today: date) -> bool:
    """Whether a period ending on ``end`` is over, settle days included, on ``today``."""
    return today >= filmable_from(end)


def unfinished_until(
    memory_type: str | None, ends: Iterable[date | datetime], today: date
) -> date | None:
    """The day this film becomes possible, or None when it already is."""
    if memory_type in OWN_WINDOW_TYPES:
        return None
    latest = max((_day(end) for end in ends), default=None)
    if latest is None or is_finished(latest, today):
        return None
    return filmable_from(latest)


def refusal(label: str, ready: date) -> str:
    """The sentence a refused film gets: when it becomes possible, and how to make it now."""
    return (
        f"{label} is not over yet: its film can be made from {ready.isoformat()}. "
        f"To make it now anyway, ending today, add {OVERRIDE_FLAG}."
    )
