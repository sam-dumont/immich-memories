"""Hard guardrails for automatic memory variety."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from immich_memories.automation.calendar_detectors import MonthlyDetector
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.variety import apply_variety_rules
from immich_memories.tracking.models import RunMetadata

TODAY = date(2026, 8, 11)


def _candidate(
    category: CandidateCategory,
    *,
    people: list[str] | None = None,
) -> MemoryCandidate:
    return MemoryCandidate(
        memory_type=category.value,
        category=category,
        date_range_start=date(2026, 7, 1),
        date_range_end=date(2026, 7, 31),
        person_names=people or [],
        memory_key=f"{category.value}:2026-07-01:2026-07-31:",
        score=0.7,
        reason="test candidate",
        asset_count=100,
    )


def _completed(
    category: CandidateCategory,
    *,
    people: tuple[str, ...] = (),
    created_at: datetime = datetime(2026, 8, 10, 9, 0),
    completed_at: datetime | None = datetime(2026, 8, 10, 10, 0),
) -> RunMetadata:
    return RunMetadata(
        run_id=f"{category.value}-{created_at.isoformat()}",
        created_at=created_at,
        completed_at=completed_at,
        status="completed",
        memory_category=category.value,
        memory_people=people,
        source="auto",
    )


def test_same_category_cannot_repeat() -> None:
    monthly = _candidate(CandidateCategory.MONTHLY_REVIEW)

    decision = apply_variety_rules(
        [monthly],
        [_completed(CandidateCategory.MONTHLY_REVIEW)],
        TODAY,
    )

    assert decision.eligible == []
    assert decision.rejected[0].rule == "same_category_as_previous"


def test_first_matching_rule_has_stable_precedence() -> None:
    monthly = _candidate(CandidateCategory.MONTHLY_REVIEW, people=["Ada"])
    history = [
        _completed(CandidateCategory.MONTHLY_REVIEW, people=("Ada",)),
        _completed(
            CandidateCategory.MONTHLY_REVIEW,
            people=("Ada",),
            created_at=datetime(2026, 8, 9, 9, 0),
            completed_at=datetime(2026, 8, 9, 10, 0),
        ),
    ]

    decision = apply_variety_rules([monthly], history, TODAY)

    assert [item.rule for item in decision.rejected] == ["same_category_as_previous"]


def test_category_cannot_exceed_two_of_six() -> None:
    categories = [
        CandidateCategory.MONTHLY_REVIEW,
        CandidateCategory.TRIP,
        CandidateCategory.BIRTHDAY,
        CandidateCategory.TRIP,
        CandidateCategory.PERSON_SPOTLIGHT,
        CandidateCategory.ON_THIS_DAY,
    ]
    history = [
        _completed(
            category,
            created_at=datetime(2026, 8, 10 - index, 9, 0),
            completed_at=datetime(2026, 8, 10 - index, 10, 0),
        )
        for index, category in enumerate(categories)
    ]

    decision = apply_variety_rules(
        [_candidate(CandidateCategory.TRIP)],
        history,
        TODAY,
    )

    assert decision.eligible == []
    assert decision.rejected[0].rule == "category_limit_two_of_six"


def test_monthly_review_cannot_complete_twice_in_calendar_month() -> None:
    history = [
        _completed(CandidateCategory.TRIP),
        _completed(
            CandidateCategory.MONTHLY_REVIEW,
            created_at=datetime(2026, 7, 31, 23, 0),
            completed_at=datetime(2026, 8, 1, 1, 0),
        ),
    ]

    decision = apply_variety_rules(
        [_candidate(CandidateCategory.MONTHLY_REVIEW)],
        history,
        TODAY,
    )

    assert decision.eligible == []
    assert decision.rejected[0].rule == "monthly_review_already_completed_this_month"


def test_person_cannot_repeat_across_last_two_person_bearing_runs() -> None:
    history = [
        _completed(CandidateCategory.TRIP),
        _completed(CandidateCategory.PERSON_SPOTLIGHT, people=("Ada Smith",)),
        _completed(CandidateCategory.ON_THIS_DAY),
        _completed(CandidateCategory.BIRTHDAY, people=("Bob",)),
    ]

    decision = apply_variety_rules(
        [_candidate(CandidateCategory.MULTI_PERSON, people=["  ADA\tSMITH ", "Carol"])],
        history,
        TODAY,
    )

    assert decision.eligible == []
    assert decision.rejected[0].rule == "person_in_last_two_person_runs"


def test_monthly_detector_only_proposes_latest_completed_month() -> None:
    assets = {
        "2026-07": 100,
        "2026-06": 90,
        "2026-05": 80,
        "2026-04": 70,
        "2026-03": 60,
        "2026-02": 50,
    }

    candidates = MonthlyDetector().detect(assets, [], set(), MagicMock(), TODAY)

    assert [
        (candidate.date_range_start.year, candidate.date_range_start.month)
        for candidate in candidates
    ] == [(2026, 7)]


def test_activity_burst_is_independent_from_monthly_review_cadence() -> None:
    history = [
        _completed(CandidateCategory.TRIP),
        _completed(CandidateCategory.MONTHLY_REVIEW),
    ]
    activity_burst = _candidate(CandidateCategory.ACTIVITY_BURST)

    decision = apply_variety_rules([activity_burst], history, TODAY)

    assert decision.eligible == [activity_burst]
    assert decision.rejected == []


def test_person_outside_last_two_person_runs_is_eligible() -> None:
    history = [
        _completed(CandidateCategory.PERSON_SPOTLIGHT, people=("Ada",)),
        _completed(CandidateCategory.ON_THIS_DAY),
        _completed(CandidateCategory.BIRTHDAY, people=("Bob",)),
        _completed(CandidateCategory.TRIP),
        _completed(CandidateCategory.PERSON_SPOTLIGHT, people=("Carol",)),
    ]
    carol = _candidate(CandidateCategory.MULTI_PERSON, people=["Carol", "Dani"])

    decision = apply_variety_rules([carol], history, TODAY)

    assert decision.eligible == [carol]
    assert decision.rejected == []


def test_a_backfill_may_follow_a_backfill_but_another_category_may_not_repeat():
    history = [_completed(CandidateCategory.BACKFILL)]

    backfill = apply_variety_rules([_candidate(CandidateCategory.BACKFILL)], history, TODAY)
    album = apply_variety_rules(
        [_candidate(CandidateCategory.ALBUM)], [_completed(CandidateCategory.ALBUM)], TODAY
    )

    assert [c.category for c in backfill.eligible] == [CandidateCategory.BACKFILL]
    assert [r.rule for r in album.rejected] == ["same_category_as_previous"]


def test_six_backfills_in_a_row_still_yield_a_backfill_but_other_categories_stay_capped():
    backfills = [
        _completed(CandidateCategory.BACKFILL, created_at=datetime(2026, 8, 5 + i, 9, 0))
        for i in range(6)
    ]
    # Newest first: a trip last, two albums before it.
    others = [
        _completed(CandidateCategory.TRIP, created_at=datetime(2026, 8, 9, 9, 0)),
        _completed(CandidateCategory.ALBUM, created_at=datetime(2026, 8, 8, 9, 0)),
        _completed(CandidateCategory.ALBUM, created_at=datetime(2026, 8, 7, 9, 0)),
    ]

    backfill = apply_variety_rules([_candidate(CandidateCategory.BACKFILL)], backfills, TODAY)
    album = apply_variety_rules([_candidate(CandidateCategory.ALBUM)], others, TODAY)

    assert [c.category for c in backfill.eligible] == [CandidateCategory.BACKFILL]
    assert [r.rule for r in album.rejected] == ["category_limit_two_of_six"]


def _made(category: CandidateCategory, days_ago: int, *, seconds: float = 60.0) -> RunMetadata:
    run = _completed(
        category,
        created_at=datetime(2026, 8, 11, 3) - timedelta(days=days_ago),
        completed_at=datetime(2026, 8, 11, 4) - timedelta(days=days_ago),
    )
    return replace(run, output_duration_seconds=seconds)


def _rules(candidate: MemoryCandidate, history: list[RunMetadata]) -> list[str]:
    return [item.rule for item in apply_variety_rules([candidate], history, TODAY).rejected]


def test_on_this_day_comes_once_in_seven_days() -> None:
    trip, on_this_day = CandidateCategory.TRIP, CandidateCategory.ON_THIS_DAY

    assert _rules(_candidate(on_this_day), [_made(trip, 1), _made(on_this_day, 6)]) == [
        "on_this_day_made_this_week"
    ]
    assert _rules(_candidate(on_this_day), [_made(trip, 1), _made(on_this_day, 7)]) == []


def test_one_special_day_or_holiday_in_seven_days() -> None:
    day, holiday = CandidateCategory.EMERGENT_DAY, CandidateCategory.HOLIDAY
    trips = [_made(CandidateCategory.TRIP, 1), _made(CandidateCategory.ALBUM, 2)]

    for due in (day, holiday):
        assert _rules(_candidate(due), [*trips, _made(day, 6)]) == [
            "special_day_or_holiday_made_this_week"
        ]
        assert _rules(_candidate(due), [*trips, _made(holiday, 7)]) == []


def test_on_this_day_keeps_a_night_between_itself_and_a_special_day() -> None:
    on_this_day, day = CandidateCategory.ON_THIS_DAY, CandidateCategory.EMERGENT_DAY
    waits, last_chance = _candidate(day), _candidate(day)
    waits.extra_params["last_night"] = TODAY + timedelta(days=1)
    last_chance.extra_params["last_night"] = TODAY

    assert _rules(_candidate(on_this_day), [_made(day, 1)]) == ["anniversary_film_last_night"]
    assert _rules(_candidate(on_this_day), [_made(day, 2)]) == []
    assert _rules(waits, [_made(on_this_day, 1)]) == ["anniversary_film_last_night"]
    assert _rules(last_chance, [_made(on_this_day, 1)]) == []


def test_one_long_film_in_seven_days_but_a_birthday_is_never_held_back() -> None:
    year = replace(
        _candidate(CandidateCategory.YEAR_IN_REVIEW),
        memory_type="year_in_review",
        date_range_start=date(2024, 1, 1),
        date_range_end=date(2024, 12, 31),
        asset_count=5000,
    )
    birthday = replace(year, category=CandidateCategory.BIRTHDAY, memory_type="person_spotlight")
    long_one = [_made(CandidateCategory.TRIP, 1), _made(CandidateCategory.SEASON, 6, seconds=400)]

    assert _rules(year, long_one) == ["long_film_made_this_week"]
    assert _rules(birthday, long_one) == []
    assert _rules(year, [_made(CandidateCategory.SEASON, 7, seconds=400)]) == []
    assert _rules(_candidate(CandidateCategory.TRIP), long_one[1:]) == []


def test_films_older_than_the_last_six_no_longer_count_towards_the_rotation() -> None:
    kinds = [c for c in CandidateCategory if c is not CandidateCategory.TRIP][:6]
    history = [_made(kind, n + 1) for n, kind in enumerate(kinds)]
    history += [_made(CandidateCategory.TRIP, 8), _made(CandidateCategory.TRIP, 9)]

    assert _rules(_candidate(CandidateCategory.TRIP), history) == []


def test_a_birthday_is_not_given_up_for_a_month_film_of_the_same_person() -> None:
    month = _completed(CandidateCategory.PERSON_MONTHLY, people=("ada",))

    assert _rules(_candidate(CandidateCategory.BIRTHDAY, people=["Ada"]), [month]) == []
    assert _rules(_candidate(CandidateCategory.PERSON_SPOTLIGHT, people=["Ada"]), [month]) == [
        "person_in_last_two_person_runs"
    ]
