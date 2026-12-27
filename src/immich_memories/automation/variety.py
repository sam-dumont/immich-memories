"""Pure cadence and rotation rules for automatic memory candidates."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from immich_memories.automation.candidates import (
    LAST_NIGHT,
    NOW_OR_NEVER,
    CandidateCategory,
    MemoryCandidate,
)
from immich_memories.automation.expected_length import expected_seconds
from immich_memories.tracking.models import RunMetadata, normalize_memory_people

# How many of the last films the rotation looks at.
ROTATION = 6
# One On This Day, one special day or holiday and one long film in this time: none may fill the week.
_ONCE_IN = timedelta(days=7)
_LONG_FILM_SECONDS = 300.0


@dataclass(frozen=True)
class RejectedCandidate:
    """A candidate excluded by one stable variety rule."""

    candidate: MemoryCandidate
    rule: str


@dataclass(frozen=True)
class VarietyDecision:
    """Eligible candidates and explainable hard-rule rejections."""

    eligible: list[MemoryCandidate]
    rejected: list[RejectedCandidate]


def apply_variety_rules(
    candidates: list[MemoryCandidate],
    recent_auto_runs: list[RunMetadata],
    today: date,
) -> VarietyDecision:
    """Reject repetitive automatic candidates without weakening constraints.

    ``recent_auto_runs`` are the films automation made on its own, newest first; one somebody
    asked for paces nothing.
    """
    previous = recent_auto_runs[0] if recent_auto_runs else None
    category_counts = Counter(run.memory_category for run in recent_auto_runs[:ROTATION])
    eligible: list[MemoryCandidate] = []
    rejected: list[RejectedCandidate] = []

    for candidate in candidates:
        rule = rejection_rule(
            candidate,
            previous,
            category_counts,
            recent_auto_runs,
            today,
        )
        if rule is None:
            eligible.append(candidate)
        else:
            rejected.append(RejectedCandidate(candidate=candidate, rule=rule))

    return VarietyDecision(eligible=eligible, rejected=rejected)


def rejection_rule(
    candidate: MemoryCandidate,
    previous: RunMetadata | None,
    category_counts: Counter[str | None],
    recent_auto_runs: list[RunMetadata],
    today: date,
) -> str | None:
    return (
        _category_rule(candidate.category, previous, category_counts)
        or _calendar_rule(candidate, recent_auto_runs, today)
        or _person_rule(candidate, recent_auto_runs)
    )


def _category_rule(
    category: CandidateCategory, previous: RunMetadata | None, counts: Counter[str | None]
) -> str | None:
    # Backfill is the filler for quiet nights, so it is exempt from both repeat rules: it has
    # the lowest base score and loses to anything fuller.
    if category is CandidateCategory.BACKFILL:
        return None
    if previous is not None and previous.memory_category == category.value:
        return "same_category_as_previous"
    return "category_limit_two_of_six" if counts[category.value] >= 2 else None


def _calendar_rule(
    candidate: MemoryCandidate, recent_auto_runs: list[RunMetadata], today: date
) -> str | None:
    """What may come once a week or once a month, however few other films were made."""
    category = candidate.category
    this_week = [run for run in recent_auto_runs if today - _made_on(run) < _ONCE_IN]
    if category is CandidateCategory.ON_THIS_DAY and _made({category}, this_week):
        return "on_this_day_made_this_week"
    if category in NOW_OR_NEVER and _made(NOW_OR_NEVER, this_week):
        return "special_day_or_holiday_made_this_week"
    if _next_to_another_anniversary(candidate, this_week, today):
        return "anniversary_film_last_night"
    if (
        category is not CandidateCategory.BIRTHDAY
        and expected_seconds(candidate) >= _LONG_FILM_SECONDS
        and any((run.output_duration_seconds or 0) >= _LONG_FILM_SECONDS for run in this_week)
    ):
        return "long_film_made_this_week"
    month = (today.year, today.month)
    this_month = [r for r in recent_auto_runs if (_made_on(r).year, _made_on(r).month) == month]
    if category is CandidateCategory.MONTHLY_REVIEW and _made({category}, this_month):
        return "monthly_review_already_completed_this_month"
    return None


def _next_to_another_anniversary(
    candidate: MemoryCandidate, this_week: list[RunMetadata], today: date
) -> bool:
    """On This Day and a special day or holiday keep a night apart, unless this is the last one."""
    last_night = [run for run in this_week if today - _made_on(run) <= timedelta(days=1)]
    if candidate.category is CandidateCategory.ON_THIS_DAY:
        return _made(NOW_OR_NEVER, last_night)
    return (
        candidate.category in NOW_OR_NEVER
        and _made({CandidateCategory.ON_THIS_DAY}, last_night)
        and today < candidate.extra_params.get(LAST_NIGHT, today)
    )


def _person_rule(candidate: MemoryCandidate, recent_auto_runs: list[RunMetadata]) -> str | None:
    if candidate.category is CandidateCategory.BIRTHDAY:
        # It comes once a year, and its person's month films would hold it back past its time.
        return None
    person_runs = [run for run in recent_auto_runs if run.memory_people][:2]
    recent_people = {person for run in person_runs for person in run.memory_people}
    if set(normalize_memory_people(candidate.person_names)) & recent_people:
        return "person_in_last_two_person_runs"
    return None


def _made(categories: Collection[CandidateCategory], runs: list[RunMetadata]) -> bool:
    return any(run.memory_category in {c.value for c in categories} for run in runs)


def _made_on(run: RunMetadata) -> date:
    return (run.completed_at or run.created_at).date()
