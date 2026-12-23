"""On this day goes short only when the years run out of distinct shots (#2134).

A ten-year window around one date holds a few busy recent years and many ordinary ones. Weighed
against the busy years the ordinary ones read as background, and the draft used to fund the busy
years alone: a 45 s film shipped a handful of shots from two or three years.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from immich_memories.analysis.film.intent import build_editorial_intent
from immich_memories.timeperiod import DateRange
from tests.editorial_film_fixtures import Day, film_source
from tests.test_editorial_depth_fill import _run
from tests.test_editorial_story_first_planner import StoryJudge
from tests.test_editorial_story_first_planner import run as run_with_a_model


def _years_of_this_day(tmp_path, years, *, busy=()):
    """Three photographed days around 5 October in each year; a busy year is starred and fuller."""
    days = [
        Day(
            date(year, 10, day),
            "Home day",
            moments=4 if year in busy else 1,
            starred=year in busy and day == 5,
        )
        for year in years
        for day in (4, 5, 6)
    ]
    source = film_source(
        tmp_path,
        days,
        seconds=45,
        span=(date(years[0], 10, 4), date(years[-1], 10, 6)),
        product="on_this_day",
        pictures=3,
        picture_gap=timedelta(minutes=12),
    )
    ranges = tuple(
        DateRange(datetime(y, 10, 4, tzinfo=UTC), datetime(y, 10, 6, 23, 59, tzinfo=UTC))
        for y in years
    )
    case = replace(source.case, ranges=ranges)
    return replace(
        source, case=case, intent=build_editorial_intent("on_this_day", ranges, brief=case.brief)
    )


def _years(plan):
    return {carrier["taken"][:4] for carrier in plan["carriers"]}


def test_every_year_that_holds_pictures_gets_a_shot(tmp_path):
    years = tuple(range(2017, 2026))
    plan = _run(_years_of_this_day(tmp_path, years, busy=(2024, 2025)))

    assert _years(plan) == {str(year) for year in years}


def test_a_few_quiet_years_still_fill_the_film_from_their_own_days(tmp_path):
    plan = _run(_years_of_this_day(tmp_path, (2023, 2024, 2025)))

    content = sum(carrier["seconds"] for carrier in plan["carriers"])
    assert _years(plan) == {"2023", "2024", "2025"}
    assert content >= plan["content_cap_seconds"] - 4.5


def _soft_year(source, year):
    """Every picture of one year carries the blur warning, as a year shot all out of focus."""
    for asset_id, asset in source.assets.items():
        if asset.file_created_at.year == year:
            source.annotations[asset_id] += " | SOFT (blurry)"
    return source


def test_a_year_of_only_blurry_pictures_still_gets_its_shot(tmp_path):
    # A lone blurry frame leaves its moment unfunded, but a year the film promised a voice has
    # nothing else to show: leaving it out also left one year of two, and the film was refused.
    plan = _run(_soft_year(_years_of_this_day(tmp_path, (2008, 2025)), 2008))

    assert plan["status"] != "insufficient_material"
    assert _years(plan) == {"2008", "2025"}


def _around_the_day(tmp_path, days, years):
    """A film named after 5 October, from windows of 4 to 6 October in each year."""
    source = film_source(
        tmp_path,
        days,
        seconds=45,
        span=(date(years[0], 10, 4), date(years[-1], 10, 6)),
        product="on_this_day",
        pictures=3,
        picture_gap=timedelta(minutes=12),
    )
    ranges = tuple(
        DateRange(datetime(y, 10, 4, tzinfo=UTC), datetime(y, 10, 6, 23, 59, tzinfo=UTC))
        for y in years
    )
    case = replace(source.case, ranges=ranges)
    return replace(
        source, case=case, intent=build_editorial_intent("on_this_day", ranges, brief=case.brief)
    )


def _days(plan, year):
    return [c["taken"][5:10] for c in plan["carriers"] if c["taken"].startswith(str(year))]


def test_a_quiet_day_comes_before_its_busier_neighbours(tmp_path):
    """The days either side are starred and fuller; the film is still named after the 5th."""
    years = tuple(range(2017, 2026))
    days = [
        Day(date(year, 10, day), "Home day", moments=1 if day == 5 else 4, starred=day != 5)
        for year in years
        for day in (4, 5, 6)
    ]

    plan = _run(_around_the_day(tmp_path, days, years))

    assert _years(plan) == {str(year) for year in years}
    assert all("10-05" in _days(plan, year) for year in years)
    on_the_day = [c for c in plan["carriers"] if c["taken"][5:10] == "10-05"]
    assert len(on_the_day) > len(plan["carriers"]) / 2


def test_the_neighbouring_days_speak_for_a_year_with_nothing_on_the_day(tmp_path):
    years = tuple(range(2017, 2026))
    days = [
        Day(date(year, 10, day), "Home day", moments=2)
        for year in years
        for day in (4, 5, 6)
        if not (year == 2019 and day == 5)
    ]

    plan = _run(_around_the_day(tmp_path, days, years))

    assert _days(plan, 2019)
    assert {d for year in years if year != 2019 for d in _days(plan, year)} == {"10-05"}


def test_the_neighbouring_days_fill_what_the_day_cannot(tmp_path):
    """Three years with one short moment on the day: the film keeps it and fills up around it."""
    years = (2023, 2024, 2025)
    days = [
        Day(date(year, 10, day), "Home day", moments=1 if day == 5 else 3)
        for year in years
        for day in (4, 5, 6)
    ]

    plan = _run(_around_the_day(tmp_path, days, years))

    for year in years:
        assert "10-05" in _days(plan, year)
    content = sum(carrier["seconds"] for carrier in plan["carriers"])
    assert content >= plan["content_cap_seconds"] - 4.5


def test_a_model_reader_is_offered_the_day_itself_first(tmp_path):
    years = tuple(range(2017, 2026))
    days = [
        Day(date(year, 10, day), "Home day", moments=1 if day == 5 else 4, starred=day != 5)
        for year in years
        for day in (4, 5, 6)
    ]

    plan = run_with_a_model(_around_the_day(tmp_path, days, years), StoryJudge())

    on_the_day = [c for c in plan["carriers"] if c["taken"][5:10] == "10-05"]
    assert len(on_the_day) > len(plan["carriers"]) / 2


def test_the_night_that_started_on_the_day_is_still_the_day(tmp_path):
    intent = _around_the_day(tmp_path, [Day(date(2025, 10, 5), "Home day")], (2024, 2025)).intent

    assert intent.on_the_day(datetime(2025, 10, 5, 0, 30))
    assert intent.on_the_day(datetime(2025, 10, 6, 1, 30))
    assert not intent.on_the_day(datetime(2025, 10, 6, 9, 0))
    assert not intent.on_the_day(datetime(2025, 10, 4, 23, 0))


def test_a_year_whose_day_cannot_stand_speaks_through_the_days_beside_it(tmp_path):
    years = tuple(range(2017, 2026))
    days = [Day(date(y, 10, d), "Home day", moments=2) for y in years for d in (4, 5, 6)]
    source = _around_the_day(tmp_path, days, years)
    for asset_id, asset in source.assets.items():
        if asset.file_created_at.date() == date(2019, 10, 5):
            # An empty scene with nobody in it: nothing the standing gate lets through.
            taken = asset.file_created_at.isoformat()
            source.annotations[asset_id] = f"{taken} | A bowl on a table. | activity=none"

    plan = _run(source)

    assert _years(plan) == {str(year) for year in years}
    assert set(_days(plan, 2019)) <= {"10-04", "10-06"}
