"""How long an automatic film will roughly run, guessed from what its detector already knows."""

from __future__ import annotations

from datetime import date, timedelta

from immich_memories.automation.calendar_detectors import YearlyDetector
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.expected_length import expected_seconds
from immich_memories.config.loader import Config


def film(category: CandidateCategory, memory_type: str, pictures: int, days: int = 1):
    start = date(2025, 3, 1)
    return MemoryCandidate(
        memory_type=memory_type,
        category=category,
        date_range_start=start,
        date_range_end=start + timedelta(days=days - 1),
        person_names=[],
        memory_key=f"{category}:{pictures}:{days}",
        score=0.5,
        reason="r",
        asset_count=pictures,
    )


C = CandidateCategory
# Rounded from automatic films that were made: the kind, the pictures and days the detector knew,
# and how long the film came out. The two albums of a single event are nearly all repeats.
MADE = [
    (C.TRIP, "trip", 200, 7, 136),
    (C.TRIP, "trip", 680, 9, 118),
    (C.ALBUM, "album", 220, 1, 18),
    (C.ALBUM, "album", 270, 3, 32),
    (C.EMERGENT_DAY, "special_day", 10, 1, 16),
    (C.EMERGENT_DAY, "special_day", 20, 1, 12),
    (C.EMERGENT_DAY, "special_day", 35, 1, 12),
    (C.EMERGENT_DAY, "special_day", 45, 1, 56),
    (C.EMERGENT_DAY, "special_day", 80, 1, 41),
    (C.EMERGENT_DAY, "special_day", 100, 1, 49),
    (C.EMERGENT_DAY, "special_day", 190, 1, 78),
    (C.EMERGENT_DAY, "special_day", 200, 1, 48),
    (C.MONTHLY_REVIEW, "monthly_highlights", 570, 30, 60),
    (C.BACKFILL, "monthly_backfill", 1000, 31, 59),
    (C.BACKFILL, "monthly_backfill", 1100, 31, 60),
    (C.PERSON_MONTHLY, "person_monthly", 24, 31, 20),
    (C.PERSON_MONTHLY, "person_monthly", 26, 30, 34),
    (C.PERSON_MONTHLY, "person_monthly", 30, 31, 28),
    (C.PERSON_MONTHLY, "person_monthly", 60, 31, 24),
    (C.PERSON_MONTHLY, "person_monthly", 85, 31, 57),
    (C.PERSON_MONTHLY, "person_monthly", 200, 30, 59),
    (C.PERSON_MONTHLY, "person_monthly", 400, 31, 55),
    (C.BIRTHDAY, "person_spotlight", 120, 366, 58),
    (C.BIRTHDAY, "person_spotlight", 150, 366, 120),
    (C.BIRTHDAY, "person_spotlight", 160, 366, 112),
    (C.BIRTHDAY, "person_spotlight", 1000, 366, 604),
    (C.MULTI_PERSON, "multi_person", 1000, 365, 600),
    (C.PERSON_SPOTLIGHT, "person_spotlight", 7000, 365, 601),
    (C.YEAR_IN_REVIEW, "year_in_review", 6000, 365, 599),
    (C.SEASON, "season", 3500, 91, 190),
    (C.HOLIDAY, "holiday", 330, 10600, 57),
    (C.HOLIDAY, "holiday", 1000, 10600, 58),
    (C.ON_THIS_DAY, "on_this_day", 17, 1, 44),
    (C.ON_THIS_DAY, "on_this_day", 23, 1, 43),
]


def test_most_guesses_are_close_to_the_films_that_were_made():
    off = sorted(
        abs(expected_seconds(film(category, kind, pictures, days)) - seconds) / seconds
        for category, kind, pictures, days, seconds in MADE
    )

    assert off[len(off) // 2] <= 0.10
    assert sum(error <= 1 / 3 for error in off) >= 0.7 * len(off)


def test_few_pictures_carry_less_than_the_kinds_own_length():
    full = expected_seconds(film(CandidateCategory.TRIP, "trip", 300, 10))
    sparse = expected_seconds(film(CandidateCategory.TRIP, "trip", 30, 10))

    assert sparse < full / 2


def test_a_year_whose_pictures_are_nearly_all_of_one_month_is_a_short_film():
    config = Config()
    one_party = {"2019-07": 220, "2019-09": 8, "2019-12": 7}
    all_year = {f"2019-{month:02d}": 40 for month in range(1, 13)}

    lengths = [
        expected_seconds(YearlyDetector().detect(months, [], set(), config, date(2026, 6, 1))[0])
        for months in (one_party, all_year)
    ]

    assert lengths == [75, 480]


def test_a_special_day_carries_more_than_an_album_of_one_day():
    day = film(CandidateCategory.EMERGENT_DAY, "special_day", 63)
    album = film(CandidateCategory.ALBUM, "album", 63)

    assert expected_seconds(day) >= 45 > expected_seconds(album)


def test_an_album_of_one_day_is_never_long():
    assert expected_seconds(film(CandidateCategory.ALBUM, "album", 400, 1)) <= 60


def test_nothing_to_show_has_no_length():
    assert expected_seconds(film(CandidateCategory.ALBUM, "album", 0, 5)) == 0
