"""Keep a repeatedly-failing candidate out of the nightly slot for a while.

Every automation attempt already records its outcome against a memory key, but
selection only ever read the *completed* ones. A candidate that cannot render
therefore stayed permanently eligible and won again every night -- one real log
shows the same monthly candidate launched nine nights in a row, each attempt
consuming the whole nightly run and producing nothing.

The backoff grows with the streak and is capped, so a candidate broken by
something temporary (a missing asset that gets re-uploaded, a server that was
down) always comes back rather than being written off forever.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from operator import itemgetter
from typing import TYPE_CHECKING

from immich_memories.automation.candidates import memory_identity
from immich_memories.automation.models import DECLINED_REASON
from immich_memories.automation.reasons import Day, Reason, because, named
from immich_memories.automation.state_store import FailureStreak
from immich_memories.memory_types.factory import list_memory_types

if TYPE_CHECKING:
    from immich_memories.automation.candidates import MemoryCandidate

logger = logging.getLogger(__name__)

# One failure is noise. Two in a row is usually a memory that tonight will not fix.
_MIN_FAILURES = 2
_WINDOW_BY_STREAK: dict[int, timedelta] = {
    2: timedelta(hours=24),
    3: timedelta(days=3),
}
_MAX_WINDOW = timedelta(days=7)


def backoff_window(failures: int) -> timedelta | None:
    """How long a candidate waits after this many consecutive failures."""
    if failures < _MIN_FAILURES:
        return None
    return _WINDOW_BY_STREAK.get(failures, _MAX_WINDOW)


def suppressed_keys(
    streaks: dict[str, FailureStreak],
    now: datetime,
) -> dict[str, str]:
    """Memory keys still inside their backoff window, mapped to a reason.

    A streak with no recorded failure time is never suppressed: incomplete
    telemetry should not strand a candidate.
    """
    suppressed: dict[str, str] = {}
    for key, streak in streaks.items():
        if streak.declined and streak.last_failed_at is not None:
            if now - streak.last_failed_at < _MAX_WINDOW:
                suppressed[key] = because(
                    "{reason}, retrying after 7d", reason=_why_declined(streak)
                )
            continue
        window = backoff_window(streak.count)
        if window is None or streak.last_failed_at is None:
            continue
        if now - streak.last_failed_at < window:
            suppressed[key] = _retrying(streak.count, window)
    return suppressed


def _why_declined(streak: FailureStreak) -> Reason:
    """The decline's own reason when it gave one, else that there was nothing to film."""
    return named(streak.reason if ": " in streak.reason else DECLINED_REASON)


def recently_declined(
    streaks: dict[str, FailureStreak], now: datetime
) -> list[tuple[str, FailureStreak]]:
    """The memories sitting out because their period held too little, latest first."""
    waiting = [
        (key, streak, streak.last_failed_at)
        for key, streak in streaks.items()
        if streak.declined
        and streak.last_failed_at is not None
        and now - streak.last_failed_at < _MAX_WINDOW
    ]
    waiting.sort(key=itemgetter(2), reverse=True)
    return [(key, streak) for key, streak, _when in waiting]


def _retrying(failures: int, window: timedelta) -> Reason:
    hours = int(window.total_seconds() // 3600)
    if hours < 48:
        return because("failed {count}x, retrying after {hours}h", count=failures, hours=hours)
    return because("failed {count}x, retrying after {days}d", count=failures, days=hours // 24)


def drop_backed_off(
    candidates: list[MemoryCandidate],
    streaks: dict[str, FailureStreak],
    now: datetime,
) -> tuple[list[MemoryCandidate], dict[str, str]]:
    """Filter out candidates that are waiting out a failure streak.

    Returns the survivors and the suppressions, so the caller can tell an
    operator why a memory they expected is missing.
    """
    suppressed = suppressed_keys(streaks, now)
    survivors = []
    for candidate in candidates:
        identity = memory_identity(candidate.memory_key)
        if identity not in suppressed:
            survivors.append(candidate)
        elif identity != candidate.memory_key:
            # Report it under today's key, which still names its dates.
            suppressed[candidate.memory_key] = suppressed.pop(identity)
    for key, reason in sorted(suppressed.items()):
        logger.info("Skipping %s: %s", backoff_label(key), reason)
    return survivors, suppressed


def backoff_label(memory_key: str) -> Reason:
    """Name a waiting film without showing account, album or person identifiers."""
    names = {item["type"]: item["name"] for item in list_memory_types()}
    names["album"] = "Album"
    kind = names.get(memory_key.partition(":")[0], "Memory")
    film = named(kind, "Special day" if kind == "Special Day" else kind)
    days = [Day(date.fromisoformat(day)) for day in re.findall(r"\d{4}-\d{2}-\d{2}", memory_key)]
    if not days:
        return film
    if len(days) == 1:
        return because("{film}: {day}", film=film, day=days[0])
    return because("{film}: {start} to {end}", film=film, start=days[0], end=days[1])
