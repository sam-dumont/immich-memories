"""Proposing the days the catalogue already decided were worth something.

The other detectors read the calendar or a bulk statistic. This one reads a
judgement that was made in advance and written down, which is what makes the
result feel unrequested rather than scheduled.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from immich_memories.automation.candidates import (
    LAST_NIGHT,
    CandidateCategory,
    MemoryCandidate,
    explain_empty,
    make_memory_key,
)
from immich_memories.automation.catalogue import hours_awake
from immich_memories.automation.reasons import Day, Reason, because, named
from immich_memories.automation.special_day_scan import anniversaries_due, same_day_in

if TYPE_CHECKING:
    from immich_memories.automation.special_day_scan import DiscoveredDay

# Ten years reads louder than nine, and five louder than seven. The ladder is
# what puts a decade above every other detector and leaves a seventh
# anniversary competing rather than pre-empting.
_DECADE = 1.00
_HALF_DECADE = 0.85
_ORDINARY = 0.60


def _roundness(years: int) -> float:
    if years % 10 == 0:
        return _DECADE
    return _HALF_DECADE if years % 5 == 0 else _ORDINARY


@dataclass(frozen=True)
class SpecialDayDue:
    """A catalogued day whose anniversary is near, and not filmed for it yet."""

    entry: DiscoveredDay
    years: int
    memory_key: str

    @property
    def anniversary(self) -> date:
        return same_day_in(self.entry.day, self.entry.day.year + self.years)


def years_ago(years: int, anniversary: date, today: date) -> Reason:
    """How long ago the day was, naming its date unless today is the anniversary itself."""
    if anniversary == today:
        return (
            because("1 year ago today")
            if years == 1
            else because("{years} years ago today", years=years)
        )
    day = Day(anniversary, "day_of_year")
    if years == 1:
        return because("1 year ago on {day}", day=day)
    return because("{years} years ago on {day}", years=years, day=day)


class SpecialDayDetector:
    """Propose a catalogued day when its anniversary comes round."""

    BASE_SCORE = 0.8
    WINDOW_DAYS = 3

    def due(
        self, catalogue: list[DiscoveredDay], today: date, generated_keys: Collection[str]
    ) -> list[SpecialDayDue]:
        """Every catalogued day with an unfilmed anniversary near today, roundest first."""
        found = []
        for entry, years in anniversaries_due(catalogue, today, window_days=self.WINDOW_DAYS):
            # Keyed by the anniversary as well as the day, so a day that got
            # its memory at ten can still get one at fifteen.
            discriminator = f"{years}y"
            if entry.event_id is not None:
                discriminator += f":{entry.event_id}"
            key = make_memory_key("special_day", entry.day, entry.day, discriminator=discriminator)
            if key not in generated_keys:
                found.append(SpecialDayDue(entry, years, key))
        return found

    def detect(
        self,
        assets_by_month: dict[str, int],
        people: list[Any],
        generated_keys: set[str],
        config: Any,
        today: date,
        catalogue: list[DiscoveredDay] | None = None,
        notes: list[str] | None = None,
        usable: Mapping[str, int | None] | None = None,
        holidays: Mapping[date, str] | None = None,
    ) -> list[MemoryCandidate]:
        """Emit one candidate per catalogued day with an anniversary near today.

        ``usable`` is how many pictures a film of each due day may use, by memory key; a day it
        does not answer for keeps the catalogue's count. ``holidays`` names the well-known dates
        around today: a day on one of them still ahead waits for it.
        """
        if not catalogue:
            return explain_empty(
                [], notes, because("No special day film: the catalogue has no days to suggest")
            )

        candidates: list[MemoryCandidate] = []
        left_out: list[str] = []
        for due in self.due(catalogue, today, generated_keys):
            entry, years, anniversary = due.entry, due.years, due.anniversary
            holiday = (holidays or {}).get(anniversary)
            if holiday is not None and anniversary > today:
                left_out.append(
                    because(
                        "No special day film of {day} yet: it waits for {holiday}",
                        day=Day(entry.day),
                        holiday=named(holiday),
                    )
                )
                continue
            counted = (usable or {}).get(due.memory_key)
            photos = entry.photos if counted is None else counted
            if not photos:
                left_out.append(
                    because(
                        "No special day film of {day}: a film may use none of its pictures",
                        day=Day(entry.day),
                    )
                )
                continue
            candidates.append(
                MemoryCandidate(
                    memory_type="special_day",
                    category=CandidateCategory.EMERGENT_DAY,
                    date_range_start=entry.day,
                    date_range_end=entry.day,
                    person_names=[],
                    memory_key=due.memory_key,
                    score=self.BASE_SCORE * _roundness(years),
                    # Evidence, never the title. This string reaches
                    # `auto suggest --json`, the attempt row, and the
                    # notification payload, and the title names real people.
                    reason=because(
                        "{when} · {count} photos over {hours} hours",
                        when=years_ago(years, anniversary, today),
                        count=photos,
                        hours=round(hours_awake(entry)),
                    ),
                    asset_count=photos,
                    extra_params={
                        # The dates above are the day itself, honestly. What is
                        # timely is the anniversary, and the scorer is told so
                        # here instead of being handed a doctored date range.
                        "recency_date": anniversary,
                        LAST_NIGHT: anniversary + timedelta(days=self.WINDOW_DAYS),
                        "source": "special-days catalogue",
                        **({"event_id": entry.event_id} if entry.event_id is not None else {}),
                    },
                )
            )
        if notes is not None:
            notes.extend(left_out)
        if left_out:
            return candidates
        return explain_empty(
            candidates,
            notes,
            because("No special day film: no unfilmed anniversary is within three days of today"),
        )
