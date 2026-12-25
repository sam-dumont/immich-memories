"""Seasons and months in a request: the model names them, code computes the days."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

import pytest

from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.linking import Household, WhenLink, WhoLink, link_when
from immich_memories.free_text.trace import explain
from immich_memories.free_text.translate import Ask, household_of, translate
from immich_memories.memory_types.date_builders import build_season
from tests.free_text.banked import NO_SEASON, BankedAsker, QuestionAsker
from tests.free_text.eval_library import HOME, household_library

CHRISTMAS = date(2026, 12, 25)
WITHIN = NO_SEASON["taken"]
SINCE = "since then: from it until today"


def _which(starts: str):
    def pick(schema: Mapping[str, Any]) -> dict[str, Any]:
        options = schema["properties"]["choice"]["enum"]
        return {"reason": "", "choice": next(o for o in options if o.startswith(starts))}

    return pick


def _when(
    name: str,
    which: str = "",
    *,
    today: date = CHRISTMAS,
    taken: str = WITHIN,
    request: str = "the lake",
    hemisphere: str = "north",
    then: Mapping[str, Any] | None = None,
) -> WhenLink:
    answers: list[Any] = [{"name": name, "taken": taken}]
    if which:
        answers += [_which(which)] * 3
    if then:
        answers.append(then)
    # WHY: stands in for the model server: the season it names, which one, then any dates.
    asker = BankedAsker(*answers)
    household = Household({}, hemisphere=hemisphere)
    return link_when(request, ("then",), WhoLink(), household, asker, today=today)


def _days(when: WhenLink) -> tuple[date | None, date | None]:
    return when.start, when.end


@pytest.mark.parametrize(
    ("today", "this", "last"),
    [
        # In December this winter has begun; the last one is the one before it.
        (date(2026, 12, 25), 2026, 2025),
        # Outside a winter, this and last are both the one that just ended.
        (date(2026, 3, 10), 2025, 2025),
        (date(2026, 7, 10), 2025, 2025),
        (date(2026, 10, 10), 2025, 2025),
        # In January the winter that began in December goes on.
        (date(2027, 1, 5), 2026, 2025),
    ],
)
def test_this_winter_is_the_latest_begun_and_last_winter_the_latest_over(
    today: date, this: int, last: int
) -> None:
    # The days are the season film's own: `--season winter --year <this>`.
    def film(year: int) -> tuple[date, date]:
        span = build_season("winter", year)
        return span.start.date(), span.end.date()

    assert _days(_when("winter", "this", today=today)) == film(this)
    assert _days(_when("winter", "last", today=today)) == film(last)


def test_next_summer_is_the_first_that_has_not_begun() -> None:
    assert _days(_when("summer", "next")) == (date(2027, 6, 1), date(2027, 8, 31))


def test_a_season_follows_the_home_hemisphere() -> None:
    south = _when("summer", "this", hemisphere="south")

    assert _days(south) == (date(2026, 12, 1), date(2027, 2, 28))
    assert "southern hemisphere" in south.reasons[0].rule


def test_a_season_with_no_year_is_its_months_in_every_year() -> None:
    when = _when("winter", "winter in general")

    assert _days(when) == (None, None)
    assert [when.holds(date(year, 1, 9)) for year in (2012, 2026)] == [True, True]
    assert not when.holds(date(2026, 7, 9))
    assert when.reasons[0].outcome == "December, January, February of every year"


def test_a_month_is_dated_like_a_season() -> None:
    assert _when("July", "July in general").months == (7,)
    assert _days(_when("July", "last")) == (date(2026, 7, 1), date(2026, 7, 31))


def test_a_written_year_settles_which_one_without_asking() -> None:
    summer = _when("summer", request="the lake, summer 2023")
    winter = _when("winter", request="snow, winter 2023-2024")
    winter_short = _when("winter", request="snow, winter 2023/24")

    assert _days(summer) == (date(2023, 6, 1), date(2023, 8, 31))
    assert _days(winter) == _days(winter_short) == (date(2023, 12, 1), date(2024, 2, 29))


def test_several_written_years_keep_only_that_season_of_each() -> None:
    when = _when("summer", request="picnics, summers 2019 to 2021")
    short = _when("summer", request="picnics, summers 2019-21")

    assert _days(when) == _days(short) == (date(2019, 6, 1), date(2021, 8, 31))
    assert when.holds(date(2020, 7, 1)) and not when.holds(date(2020, 1, 1))
    assert when.said() == "June, July, August, 2019-06-01 to 2021-08-31"


def test_a_counted_year_comes_from_the_dates_question_and_the_days_from_code() -> None:
    # The model ends a spring in June; only its year is used.
    dated = {"date_from": "2023-03-01", "date_to": "2023-06-30"}

    when = _when("spring", "spring of last year", then=dated)

    assert _days(when) == (date(2023, 3, 1), date(2023, 5, 31))


def test_since_a_season_starts_there_and_stays_open() -> None:
    assert _days(_when("summer", "last", taken=SINCE)) == (date(2026, 6, 1), None)


def test_a_day_of_a_month_is_left_to_the_dates_question() -> None:
    day = {"date_from": "2024-07-04", "date_to": "2024-07-04"}

    when = _when(
        "July",
        taken="only a day, a week or a part of it",
        request="fireworks on 4 July 2024",
        then=day,
    )

    assert _days(when) == (date(2024, 7, 4), date(2024, 7, 4))


def _ask(when: str, lexicon: Lexicon, answers: Mapping[str, Any], **parts: Any) -> Ask:
    bank = {
        "Split the owner's request": {"who": [], "when": [when], "where": [], "what": ["garden"]},
        "Give the date range": {"date_from": None, "date_to": None},
        "one single occasion": {"reason": "", "choice": "many occasions"},
        "name the main subject itself too": {"reason": "", "choices": []},
        **answers,
    }
    view = household_library()
    return translate(
        f"garden {when}",
        view,
        household_of(view, home_base=HOME),
        lexicon,
        # WHY: stands in for the model server answering the translation's questions.
        QuestionAsker(bank),
        today=CHRISTMAS,
        **parts,
    )


def test_the_pool_of_a_season_holds_only_its_months(lexicon: Lexicon) -> None:
    asked = _ask(
        "in summer",
        lexicon,
        {
            "Which season or month does": {"name": "summer", "taken": WITHIN},
            "Which summer does it": _which("summer in general"),
        },
    )

    assert asked.pool.pictures
    assert {picture.taken_at.month for picture in asked.pool.pictures} <= {6, 7, 8}


def test_time_words_nothing_could_date_make_no_film_and_are_quoted(lexicon: Lexicon) -> None:
    def never(when: Any, place: Any) -> Any:
        raise AssertionError("a request with no days must not prepare the library")

    asked = _ask(
        "the day before",
        lexicon,
        {"time_words gave no dates": _which("a particular time")},
        prepare_window=never,
    )

    assert (asked.pool.verdict, asked.pool.pictures) == ("not possible", ())
    assert '"the day before"' in asked.pool.why
    trace = explain(asked)
    assert 'your words "the day before" -> not understood, so no film' in trace
    assert "VERDICT  not possible" in trace


def test_words_about_the_light_filter_nothing_and_the_trace_says_so(lexicon: Lexicon) -> None:
    asked = _ask("at dusk", lexicon, {"time_words gave no dates": _which("how the photos look")})

    assert asked.pool.verdict == "possible"
    assert 'your words "at dusk" -> any time: these words filter nothing' in explain(asked)


def test_a_year_with_no_dates_is_not_understood_either(lexicon: Lexicon) -> None:
    unread = {"who": [], "when": [], "where": [], "what": ["garden"]}

    asked = _ask("2019", lexicon, {"Split the owner's request": unread})

    assert asked.translation.when.unread == "2019"
    assert asked.pool.verdict == "not possible"


@pytest.mark.parametrize(("latitude", "expected"), [(-33.0, "south"), (48.0, "north")])
def test_the_household_hemisphere_is_the_homes(latitude: float, expected: str) -> None:
    assert household_of(household_library(), home_base=(latitude, 4.0)).hemisphere == expected
