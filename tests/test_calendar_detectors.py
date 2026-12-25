"""Tests for calendar-driven candidate detectors."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from immich_memories.automation.calendar_detectors import (
    BirthdayDetector,
    MonthlyDetector,
    OnThisDayDetector,
    PersonSpotlightDetector,
    YearlyDetector,
)
from immich_memories.automation.candidates import (
    CandidateCategory,
    MemoryCandidate,
    make_memory_key,
)


def _make_config():
    return MagicMock()


def _make_person(
    name: str,
    *,
    thumbnail: str | None = "/thumb.jpg",
    birth_date: date | None = None,
) -> MagicMock:
    p = MagicMock()
    p.name = name
    p.thumbnail_path = thumbnail
    p.id = f"id-{name.lower()}"
    p.birth_date = birth_date
    return p


# ---------------------------------------------------------------------------
# MonthlyDetector
# ---------------------------------------------------------------------------
class TestMonthlyDetector:
    def test_produces_candidate_for_latest_completed_month(self):
        today = date(2026, 3, 15)
        assets = {"2026-02": 50, "2026-01": 30, "2025-12": 20}
        detector = MonthlyDetector()

        result = detector.detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert all(isinstance(c, MemoryCandidate) for c in result)
        assert result[0].memory_type == "monthly_highlights"
        assert result[0].category is CandidateCategory.MONTHLY_REVIEW
        assert result[0].date_range_start == date(2026, 2, 1)
        assert result[0].date_range_end == date(2026, 2, 28)
        assert result[0].asset_count == 50

    def test_skips_already_generated_months(self):
        today = date(2026, 3, 15)
        assets = {"2026-02": 50, "2026-01": 30}
        feb_key = make_memory_key("monthly_highlights", date(2026, 2, 1), date(2026, 2, 28))

        result = MonthlyDetector().detect(assets, [], {feb_key}, _make_config(), today)

        assert result == []

    def test_handles_empty_assets(self):
        result = MonthlyDetector().detect({}, [], set(), _make_config(), date(2026, 3, 1))
        assert result == []

    def test_skips_months_with_zero_assets(self):
        today = date(2026, 3, 15)
        # Only Feb has assets, Jan is in range but missing from dict
        assets = {"2026-02": 10}

        result = MonthlyDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert result[0].date_range_start == date(2026, 2, 1)

    def test_does_not_emit_older_monthly_backlog(self):
        today = date(2026, 6, 15)
        assets = {
            "2026-05": 10,
            "2026-04": 10,
            "2026-03": 10,
            "2026-02": 10,
            "2026-01": 10,
            "2025-12": 10,
        }

        result = MonthlyDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert result[0].date_range_start == date(2026, 5, 1)

    def test_most_recent_month_gets_special_reason(self):
        today = date(2026, 3, 15)
        assets = {"2026-02": 50, "2026-01": 30}

        result = MonthlyDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert "most recent month" in result[0].reason

    def test_handles_year_boundary(self):
        """January should look back into prior year's months."""
        today = date(2026, 1, 10)
        assets = {"2025-12": 40, "2025-11": 25}

        result = MonthlyDetector().detect(assets, [], set(), _make_config(), today)

        assert result[0].date_range_start == date(2025, 12, 1)
        assert result[0].date_range_end == date(2025, 12, 31)

    def test_memory_key_format(self):
        today = date(2026, 4, 3)
        assets = {"2026-03": 10}

        result = MonthlyDetector().detect(assets, [], set(), _make_config(), today)

        expected_key = "monthly_highlights:2026-03-01:2026-03-31:"
        assert result[0].memory_key == expected_key


# ---------------------------------------------------------------------------
# YearlyDetector
# ---------------------------------------------------------------------------
class TestYearlyDetector:
    def test_produces_candidate_for_past_year(self):
        today = date(2026, 2, 1)
        assets = {"2025-01": 10, "2025-06": 20, "2025-12": 30}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert result[0].memory_type == "year_in_review"
        assert result[0].category is CandidateCategory.YEAR_IN_REVIEW
        assert result[0].date_range_start == date(2025, 1, 1)
        assert result[0].date_range_end == date(2025, 12, 31)
        assert result[0].asset_count == 60

    def test_skips_before_jan_15(self):
        """Don't propose year-in-review too early — wait for late imports."""
        today = date(2026, 1, 10)
        assets = {"2025-06": 100}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        assert result == []

    def test_allows_on_jan_15(self):
        today = date(2026, 1, 15)
        assets = {"2025-06": 100}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1

    def test_skips_already_generated_years(self):
        today = date(2026, 2, 1)
        assets = {"2025-06": 100}
        key = make_memory_key("year_in_review", date(2025, 1, 1), date(2025, 12, 31))

        result = YearlyDetector().detect(assets, [], {key}, _make_config(), today)

        assert result == []

    def test_handles_empty_assets(self):
        result = YearlyDetector().detect({}, [], set(), _make_config(), date(2026, 6, 1))
        assert result == []

    def test_multiple_years_sorted_recent_first(self):
        today = date(2026, 6, 1)
        assets = {"2024-03": 50, "2025-07": 80, "2023-01": 10}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        years = [c.date_range_start.year for c in result]
        assert years == sorted(years, reverse=True)

    def test_an_older_year_is_worth_as_much_as_a_recent_one(self):
        today = date(2026, 6, 1)
        assets = {"2024-03": 50, "2025-07": 80}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        assert [c.date_range_start.year for c in result] == [2025, 2024]
        assert result[0].score == result[1].score

    def test_does_not_propose_current_year(self):
        """Current year can't be a year-in-review (it's not over)."""
        today = date(2026, 6, 1)
        assets = {"2026-03": 50}

        result = YearlyDetector().detect(assets, [], set(), _make_config(), today)

        # 2026 requires cutoff of Jan 15 2027, so today < cutoff
        assert result == []


# ---------------------------------------------------------------------------
# PersonSpotlightDetector
# ---------------------------------------------------------------------------
class TestPersonSpotlightDetector:
    def test_produces_candidates_for_top_people(self):
        people = [_make_person("Ada"), _make_person("Bob"), _make_person("Carol")]
        today = date(2026, 3, 1)

        result = PersonSpotlightDetector().detect({}, people, set(), _make_config(), today)

        assert len(result) == 3
        assert result[0].memory_type == "person_spotlight"
        assert result[0].category is CandidateCategory.PERSON_SPOTLIGHT
        assert result[0].person_names == ["Ada"]
        assert result[0].date_range_start == date(2025, 1, 1)
        assert result[0].date_range_end == date(2025, 12, 31)

    def test_skips_already_generated(self):
        people = [_make_person("Ada"), _make_person("Bob")]
        today = date(2026, 3, 1)
        ada_key = make_memory_key("person_spotlight", date(2025, 1, 1), date(2025, 12, 31), ["ada"])

        result = PersonSpotlightDetector().detect({}, people, {ada_key}, _make_config(), today)

        assert len(result) == 1
        assert result[0].person_names == ["Bob"]


class TestSpotlightNeedsPicturesInTheWindow:
    """#2182: a spotlight reads last year, so only people with pictures in it qualify."""

    def test_person_with_no_pictures_last_year_gets_no_spotlight(self):
        people = [_make_person("Kim"), _make_person("Ada")]
        window_counts = {"id-kim": 0, "id-ada": 40}

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1), person_asset_counts=window_counts
        )

        assert [c.person_names for c in result] == [["Ada"]]

    def test_candidate_carries_the_window_count_and_ranks_by_it(self):
        people = [_make_person("Kim"), _make_person("Ada")]
        window_counts = {"id-kim": 5, "id-ada": 40}

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1), person_asset_counts=window_counts
        )

        assert [(c.person_names[0], c.asset_count) for c in result] == [("Ada", 40), ("Kim", 5)]


class TestBirthdayNeedsPicturesInTheWindow:
    def test_birthday_with_no_pictures_in_the_film_windows_is_not_proposed(self):
        person = _make_person("Ada", birth_date=date(2000, 3, 1))

        result = BirthdayDetector().detect(
            {}, [person], set(), _make_config(), date(2026, 3, 10), person_asset_counts={}
        )

        assert result == []

    def test_birthday_reports_the_window_count(self):
        person = _make_person("Ada", birth_date=date(2000, 3, 1))

        result = BirthdayDetector().detect(
            {},
            [person],
            set(),
            _make_config(),
            date(2026, 3, 10),
            person_asset_counts={person.id: 72},
        )

        assert result[0].asset_count == 72


# ---------------------------------------------------------------------------
# OnThisDayDetector
# ---------------------------------------------------------------------------
class TestOnThisDayDetector:
    def test_produces_on_this_day_category(self):
        today = date(2026, 3, 15)
        assets = {f"{year}-03": 10 for year in range(2021, 2026)}

        result = OnThisDayDetector().detect(assets, [], set(), _make_config(), today)

        assert len(result) == 1
        assert result[0].memory_type == "on_this_day"
        assert result[0].category is CandidateCategory.ON_THIS_DAY


# ---------------------------------------------------------------------------
# BirthdayDetector
# ---------------------------------------------------------------------------
class TestBirthdayDetector:
    def test_uses_just_completed_birthday_year_and_exact_memory_key(self):
        person = _make_person("Ada", birth_date=date(2000, 3, 1))

        result = BirthdayDetector().detect(
            {},
            [person],
            set(),
            _make_config(),
            date(2026, 3, 10),
            person_asset_counts={person.id: 100},
        )

        assert len(result) == 1
        assert result[0].memory_type == "person_spotlight"
        assert result[0].category is CandidateCategory.BIRTHDAY
        assert result[0].date_range_start == date(2025, 3, 1)
        assert result[0].date_range_end == date(2026, 3, 1)
        assert result[0].memory_key == make_memory_key(
            "person_spotlight",
            date(2025, 3, 1),
            date(2026, 3, 1),
            ["ada"],
        )

    def test_a_birthday_filmed_before_the_window_held_both_parties_is_not_proposed_again(self):
        # Before 1.0.0 the year started the day after the previous birthday; a film already
        # made under that key is the same birthday's film.
        person = _make_person("Ada", birth_date=date(2000, 3, 1))
        filmed = make_memory_key("person_spotlight", date(2025, 3, 2), date(2026, 3, 1), ["ada"])

        result = BirthdayDetector().detect(
            {},
            [person],
            {filmed},
            _make_config(),
            date(2026, 3, 10),
            person_asset_counts={person.id: 100},
        )

        assert result == []

    def test_uses_existing_leap_day_birthday_rule(self):
        person = _make_person("Leap", birth_date=date(2000, 2, 29))

        result = BirthdayDetector().detect(
            {},
            [person],
            set(),
            _make_config(),
            date(2025, 3, 10),
            person_asset_counts={person.id: 50},
        )

        assert len(result) == 1
        assert result[0].date_range_start == date(2024, 2, 29)
        assert result[0].date_range_end == date(2025, 2, 28)

    def test_uses_previous_year_occurrence_just_after_new_year(self):
        person = _make_person("New Year Eve", birth_date=date(2000, 12, 31))

        result = BirthdayDetector().detect(
            {},
            [person],
            set(),
            _make_config(),
            date(2026, 1, 3),
            person_asset_counts={person.id: 75},
        )

        assert len(result) == 1
        candidate = result[0]
        assert candidate.date_range_start == date(2024, 12, 31)
        assert candidate.date_range_end == date(2025, 12, 31)
        assert candidate.memory_key == make_memory_key(
            "person_spotlight",
            date(2024, 12, 31),
            date(2025, 12, 31),
            ["new year eve"],
        )
        assert "25 years old" in candidate.reason

    def test_handles_no_people(self):
        result = PersonSpotlightDetector().detect({}, [], set(), _make_config(), date(2026, 3, 1))
        assert result == []

    def test_skips_unnamed_people(self):
        people = [_make_person(""), _make_person("Ada")]

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1)
        )

        assert len(result) == 1
        assert result[0].person_names == ["Ada"]

    def test_skips_people_without_thumbnail(self):
        people = [_make_person("Ada", thumbnail=None), _make_person("Bob")]

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1)
        )

        assert len(result) == 1
        assert result[0].person_names == ["Bob"]

    def test_limits_to_top_5(self):
        people = [_make_person(f"Person{i}") for i in range(10)]

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1)
        )

        assert len(result) == 5

    def test_first_person_scores_highest_with_counts(self):
        people = [_make_person("Ada"), _make_person("Bob"), _make_person("Carol")]
        counts = {people[0].id: 1000, people[1].id: 500, people[2].id: 100}

        result = PersonSpotlightDetector().detect(
            {},
            people,
            set(),
            _make_config(),
            date(2026, 3, 1),
            person_asset_counts=counts,
        )

        scores = [c.score for c in result]
        assert scores == sorted(scores, reverse=True)
        assert scores[0] > scores[-1]

    def test_reason_includes_ordinal(self):
        people = [_make_person("Ada"), _make_person("Bob")]

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1)
        )

        assert "#1 most featured" in result[0].reason
        assert "#2 most featured" in result[1].reason

    def test_memory_key_uses_lowercase_name(self):
        people = [_make_person("Ada")]

        result = PersonSpotlightDetector().detect(
            {}, people, set(), _make_config(), date(2026, 3, 1)
        )

        assert "ada" in result[0].memory_key

    def test_skips_upcoming_birthday_people(self):
        """PersonSpotlightDetector skips people with upcoming birthdays."""
        people = [_make_person("Ada"), _make_person("Bob")]
        # Ada has an upcoming birthday — should be suppressed
        upcoming = {people[0].id}

        result = PersonSpotlightDetector().detect(
            {},
            people,
            set(),
            _make_config(),
            date(2026, 3, 1),
            upcoming_birthday_ids=upcoming,
        )

        assert len(result) == 1
        assert result[0].person_names == ["Bob"]
