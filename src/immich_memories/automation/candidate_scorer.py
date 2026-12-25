"""Rank the candidates automation could film tonight, the one to make first.

Five places, then the score within each: a film whose time is now, a special day or holiday that
can't come later, On This Day when its week has come round, everything that can wait, and last the
short ones. Within a place the fuller film
wins. A film never made is worth as much ten years on, so age only counts for the kinds that are
tied to a date.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta

from immich_memories.automation.candidates import (
    NOW_OR_NEVER,
    CandidateCategory,
    MemoryCandidate,
)
from immich_memories.automation.expected_length import expected_seconds, filled_share
from immich_memories.automation.reasons import Reason, because

# Candidates of one type a night offers; the rest of a backlog comes on other nights.
_MAX_PER_TYPE = 3
_TYPE_CAPS = {
    "multi_person": 2,
    "on_this_day": 1,
    "special_day": 1,
    "season": 1,
    "holiday": 1,
    "album": 1,
    "monthly_backfill": 1,
    "person_monthly": 1,
}

# Last month, a birthday and the season that just ended are wanted while they are recent.
TIMELY = frozenset(
    {CandidateCategory.MONTHLY_REVIEW, CandidateCategory.BIRTHDAY, CandidateCategory.SEASON}
)
_TIED_TO_A_DATE = TIMELY | NOW_OR_NEVER | {CandidateCategory.ON_THIS_DAY}
# A film shorter than this is a night's film only when nothing bigger waits.
SHORT_FILM_SECONDS = 45.0
# From this length on, more film is no longer more to look forward to.
_FULL_FILM_SECONDS = 120.0
# Missed months this recent go newest first; people care less about which month an older one was.
_RECENT = timedelta(days=365)

_PLACES = 5


def score_and_rank(candidates: Iterable[MemoryCandidate], today: date) -> list[MemoryCandidate]:
    """The candidates in the order automation tries them; the score says the order."""
    best: dict[str, MemoryCandidate] = {}
    for candidate in _one_missed_month(candidates, today):
        place, why = _place(candidate)
        candidate.score = (_PLACES - 1 - place + _quality(candidate, today)) / _PLACES
        candidate.reason = because("{reason} · {place}", reason=_worded(candidate), place=why)
        kept = best.get(candidate.memory_key)
        if kept is None or kept.score < candidate.score:
            best[candidate.memory_key] = candidate
    return _cap_per_type(sorted(best.values(), key=lambda c: c.score, reverse=True))


def _one_missed_month(candidates: Iterable[MemoryCandidate], today: date) -> list[MemoryCandidate]:
    """All candidates, with only the missed month to make first: newest first within a year."""
    kept: list[MemoryCandidate] = []
    missed: list[MemoryCandidate] = []
    for candidate in candidates:
        (missed if candidate.category is CandidateCategory.BACKFILL else kept).append(candidate)

    def first(month: MemoryCandidate) -> tuple[bool, date, int]:
        recent = today - month.date_range_end <= _RECENT
        long_enough = expected_seconds(month) >= SHORT_FILM_SECONDS
        return long_enough, month.date_range_end if recent else date.min, month.asset_count

    return [*kept, max(missed, key=first)] if missed else kept


def _place(candidate: MemoryCandidate) -> tuple[int, Reason]:
    seconds = expected_seconds(candidate)
    if candidate.category in TIMELY:
        return 0, because("first, while it is recent")
    if candidate.category is CandidateCategory.ON_THIS_DAY:
        return 2, because("once a week")
    if seconds < SHORT_FILM_SECONDS:
        return 4, because("short, for a night with nothing bigger")
    if candidate.category in NOW_OR_NEVER:
        return 1, because("now, it can't wait")
    return 3, because("about {minutes} min of film", minutes=max(1, round(seconds / 60)))


def _quality(candidate: MemoryCandidate, today: date) -> float:
    """How much the detector thinks of it, by how much film there is, from 0 to 1."""
    fuller = 0.4 + 0.6 * min(1.0, expected_seconds(candidate) / _FULL_FILM_SECONDS)
    score = candidate.score * fuller * filled_share(candidate)
    if candidate.category in _TIED_TO_A_DATE:
        # An anniversary is timely today however old its pictures are, and says so itself.
        timely_on = candidate.extra_params.get("recency_date") or candidate.date_range_end
        score *= max(0.5, 1.0 - (today - timely_on).days / 365.0)
    return max(0.0, min(1.0, score))


def _worded(candidate: MemoryCandidate) -> Reason:
    reason = candidate.reason
    return reason if isinstance(reason, Reason) else Reason(reason)


def _cap_per_type(ranked: list[MemoryCandidate]) -> list[MemoryCandidate]:
    counts: Counter[str] = Counter()
    kept = []
    for candidate in ranked:
        if counts[candidate.memory_type] < _TYPE_CAPS.get(candidate.memory_type, _MAX_PER_TYPE):
            counts[candidate.memory_type] += 1
            kept.append(candidate)
    return kept
