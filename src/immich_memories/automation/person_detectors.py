"""A monthly film for each person close to the owner (#2231)."""

from __future__ import annotations

import calendar
from collections.abc import Collection, Mapping
from datetime import date

from immich_memories.automation.candidates import (
    CandidateCategory,
    Detection,
    MemoryCandidate,
    make_manual_memory_key,
)
from immich_memories.automation.reasons import Day, because
from immich_memories.unfinished_period import is_finished


class PersonMonthlyDetector:
    """Proposes a person's last completed month, and the two before it as backfill."""

    BASE_SCORE = 0.6
    BACKFILL_SCORE = 0.35
    MIN_PICTURES = 15
    MIN_DAYS = 4
    LOOKBACK_MONTHS = 3

    def detect(
        self,
        people: list,
        close_ids: Collection[str],
        person_days: Mapping[str, Mapping[date, int]],
        generated_keys: Collection[str],
        today: date,
    ) -> Detection:
        """``person_days`` holds each close person's pictures per day over the lookback."""
        candidates: list[MemoryCandidate] = []
        thin: list[str] = []
        for person in people:
            if person.id not in close_ids or not person.name:
                continue
            counted = person_days.get(person.id, {})
            year, month = today.year, today.month
            for back in range(self.LOOKBACK_MONTHS):
                year, month = _previous_month(year, month)
                found, short = self._month(
                    person, counted, (year, month, back), generated_keys, today
                )
                if found:
                    candidates.append(found)
                elif short and back == 0:
                    thin.append(person.name)
        notes = self._note(thin, today)
        if not candidates and not notes:
            notes = (
                because(
                    "No person month film: no named people are marked close in the people registry"
                )
                if not any(p.id in close_ids and p.name for p in people)
                else because(
                    "No person month film: no unfilmed month in the last three has {count} pictures over {days} days",
                    count=self.MIN_PICTURES,
                    days=self.MIN_DAYS,
                ),
            )
        return Detection(candidates, notes)

    def _note(self, thin: list[str], today: date) -> tuple[str, ...]:
        if not thin:
            return ()
        last = date(*_previous_month(today.year, today.month), 1)
        return (
            because(
                "No {month} film for {people}: under {count} pictures over {days} days",
                month=Day(last, "month_name"),
                people=", ".join(thin)
                if len(thin) <= 3
                else because("{count} close people", count=len(thin)),
                count=self.MIN_PICTURES,
                days=self.MIN_DAYS,
            ),
        )

    def _month(
        self,
        person,
        counted: Mapping[date, int],
        when: tuple[int, int, int],
        generated_keys: Collection[str],
        today: date,
    ) -> tuple[MemoryCandidate | None, bool]:
        """The film of one month ``back`` months before this one; (year, month, back) is ``when``."""
        year, month, back = when
        first = date(year, month, 1)
        last = date(year, month, calendar.monthrange(year, month)[1])
        if not is_finished(last, today):
            return None, False
        key = make_manual_memory_key("monthly_highlights", first, last, [person.name])
        if key in generated_keys:
            return None, False
        days = {d: n for d, n in counted.items() if first <= d <= last}
        pictures = sum(days.values())
        if pictures < self.MIN_PICTURES or len(days) < self.MIN_DAYS:
            return None, True
        return (
            MemoryCandidate(
                memory_type="person_monthly",
                category=CandidateCategory.PERSON_MONTHLY,
                date_range_start=first,
                date_range_end=last,
                person_names=[person.name],
                memory_key=key,
                score=self.BASE_SCORE if back == 0 else self.BACKFILL_SCORE,
                reason=because(
                    "{person} in {month}, {count} pictures over {days} days",
                    person=person.name,
                    month=Day(first, "month"),
                    count=pictures,
                    days=len(days),
                ),
                asset_count=pictures,
            ),
            False,
        )


def _previous_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)
