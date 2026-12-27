"""Seasons and months in a request: the model names them, code computes the days."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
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
        # On 25 December this winter is the one that began on the 21st; before, it had not.
        (date(2026, 12, 25), 2026, 2025),
        (date(2026, 12, 21), 2026, 2025),
        (date(2026, 12, 20), 2025, 2025),
        # In January the winter that began in December goes on, until 19 March.
        (date(2027, 1, 5), 2026, 2025),
        (date(2027, 3, 19), 2026, 2025),
        # Outside a winter, this and last are both the one that just ended.
        (date(2027, 3, 20), 2026, 2026),
        (date(2026, 7, 10), 2025, 2025),
    ],
)
def test_this_winter_is_the_latest_begun_and_last_winter_the_latest_over(
    today: date, this: int, last: int
) -> None:
    def winter(year: int) -> tuple[date, date]:
        return date(year, 12, 21), date(year + 1, 3, 19)

    assert _days(_when("winter", "this", today=today)) == winter(this)
    assert _days(_when("winter", "last", today=today)) == winter(last)


def test_next_summer_is_the_first_that_has_not_begun() -> None:
    assert _days(_when("summer", "next")) == (date(2027, 6, 21), date(2027, 9, 22))


# Each northern season's first and last day; the south has the opposite one on the same days.
_SEASONS = {
    "spring": ((3, 20), (6, 20)),
    "summer": ((6, 21), (9, 22)),
    "autumn": ((9, 23), (12, 20)),
    "winter": ((12, 21), (3, 19)),
}
_OPPOSITE = {"spring": "autumn", "summer": "winter", "autumn": "spring", "winter": "summer"}


@pytest.mark.parametrize("hemisphere", ["north", "south"])
@pytest.mark.parametrize("season", list(_SEASONS))
@pytest.mark.parametrize("year", [2023, 2024])
def test_a_season_runs_from_its_first_day_to_the_eve_of_the_next(
    season: str, hemisphere: str, year: int
) -> None:
    first, last = _SEASONS[season if hemisphere == "north" else _OPPOSITE[season]]
    ends = year + 1 if last < first else year

    dated = _when(season, request=f"the lake, {season} {year}", hemisphere=hemisphere)
    yearly = _when(season, f"{season} in general", hemisphere=hemisphere)

    assert _days(dated) == (date(year, *first), date(ends, *last))
    assert _days(yearly) == (None, None)
    for when in (dated, yearly):
        assert when.holds(date(year, *first)) and when.holds(date(ends, *last))
        assert not when.holds(date(year, *first) - timedelta(days=1))
        assert not when.holds(date(ends, *last) + timedelta(days=1))


def test_a_winter_of_every_year_holds_29_february_and_crosses_new_year() -> None:
    when = _when("winter", "winter in general")

    assert when.holds(date(2024, 2, 29)) and when.holds(date(2012, 12, 31))
    assert not when.holds(date(2026, 7, 9))
    assert when.reasons[0].outcome == "21 December to 19 March of every year"
    assert _when("February", "February in general").holds(date(2024, 2, 29))


def test_the_trace_names_the_hemisphere_the_season_was_read_in() -> None:
    south = _when("summer", "this", hemisphere="south")

    assert "southern hemisphere" in south.reasons[0].rule


def test_the_season_films_keep_their_three_whole_months() -> None:
    film = build_season("summer", 2026)

    assert (film.start.date(), film.end.date()) == (date(2026, 6, 1), date(2026, 8, 31))


def test_a_month_is_dated_like_a_season() -> None:
    july = _when("July", "July in general")
    assert july.said() == "1 July to 31 July of every year"
    assert _days(_when("July", "last")) == (date(2026, 7, 1), date(2026, 7, 31))


def test_a_written_year_settles_which_one_without_asking() -> None:
    summer = _when("summer", request="the lake, summer 2023")
    winter = _when("winter", request="snow, winter 2023-2024")
    winter_short = _when("winter", request="snow, winter 2023/24")

    assert _days(summer) == (date(2023, 6, 21), date(2023, 9, 22))
    assert _days(winter) == _days(winter_short) == (date(2023, 12, 21), date(2024, 3, 19))


def test_several_written_years_keep_only_that_season_of_each() -> None:
    when = _when("summer", request="picnics, summers 2019 to 2021")
    short = _when("summer", request="picnics, summers 2019-21")

    assert _days(when) == _days(short) == (date(2019, 6, 21), date(2021, 9, 22))
    assert when.holds(date(2020, 7, 1)) and not when.holds(date(2020, 1, 1))
    assert when.said() == "21 June to 22 September, 2019-06-21 to 2021-09-22"


def test_a_counted_year_comes_from_the_dates_question_and_the_days_from_code() -> None:
    # The model ends a spring in June; only its year is used.
    dated = {"date_from": "2023-03-01", "date_to": "2023-06-30"}

    when = _when("spring", "spring of last year", then=dated)

    assert _days(when) == (date(2023, 3, 20), date(2023, 6, 20))


def test_since_a_season_starts_there_and_stays_open() -> None:
    assert _days(_when("summer", "last", taken=SINCE)) == (date(2026, 6, 21), None)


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


def test_the_pool_of_a_season_holds_only_its_days(lexicon: Lexicon) -> None:
    asked = _ask(
        "in summer",
        lexicon,
        {
            "Which season or month does": {"name": "summer", "taken": WITHIN},
            "Which summer does it": _which("summer in general"),
        },
    )

    assert asked.pool.pictures
    days = {(p.taken_at.month, p.taken_at.day) for p in asked.pool.pictures}
    assert all((6, 21) <= day <= (9, 22) for day in days)
    assert "21 June to 22 September of every year" in explain(asked)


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


@pytest.mark.parametrize(
    ("request_text", "english", "start", "end"),
    [
        ("the lake in 2024", "in 2024", date(2024, 1, 1), date(2024, 12, 31)),
        ("le lac en 2024", "in 2024", date(2024, 1, 1), date(2024, 12, 31)),
        ("der See 2024", "2024", date(2024, 1, 1), date(2024, 12, 31)),
        ("jezioro w 2024 roku", "in the year 2024", date(2024, 1, 1), date(2024, 12, 31)),
        ("the garden during 2020", "the garden during 2020", date(2020, 1, 1), date(2020, 12, 31)),
        ("sjön sedan 2024", "since 2024", date(2024, 1, 1), None),
        ("il lago dal 2022 al 2024", "from 2022 to 2024", date(2022, 1, 1), date(2024, 12, 31)),
        ("the lake, 2019-21", "2019-21", date(2019, 1, 1), date(2021, 12, 31)),
        ("el lago hasta 2020", "until 2020", None, date(2020, 12, 31)),
        ("het meer voor 2020", "before 2020", None, date(2019, 12, 31)),
    ],
)
def test_a_written_year_is_closed_unless_the_request_bounds_it(
    request_text: str, english: str, start: date | None, end: date | None
) -> None:
    # WHY: stands in for the model server, which only puts the time words in English.
    asker = BankedAsker(NO_SEASON, {"english": english})

    when = link_when(request_text, ("2024",), WhoLink(), Household({}), asker, today=CHRISTMAS)

    assert _days(when) == (start, end)


@pytest.mark.parametrize(
    ("english", "start", "end"),
    [
        ("last year", date(2025, 1, 1), date(2025, 12, 31)),
        ("during this year", date(2026, 1, 1), date(2026, 12, 31)),
        ("since last year", date(2025, 1, 1), None),
    ],
)
def test_this_and_last_year_are_counted_by_code(
    english: str, start: date, end: date | None
) -> None:
    asker = BankedAsker(NO_SEASON, {"english": english})

    when = link_when(
        "the lake l'an dernier", ("then",), WhoLink(), Household({}), asker, today=CHRISTMAS
    )

    assert _days(when) == (start, end)


@pytest.mark.parametrize(
    ("means", "end"), [("the photos of", date(2024, 12, 31)), ("the photos since", None)]
)
def test_photos_from_a_year_are_its_own_or_every_one_since_by_vote(
    means: str, end: date | None
) -> None:
    asker = BankedAsker(NO_SEASON, {"english": "from 2024"}, *[_which(means)] * 3)

    when = link_when("from 2024", ("2024",), WhoLink(), Household({}), asker, today=CHRISTMAS)

    assert _days(when) == (date(2024, 1, 1), end)


def test_a_holiday_of_a_year_is_left_to_the_dates_question(lexicon: Lexicon) -> None:
    day = {"date_from": "2024-04-01", "date_to": "2024-04-01"}
    # WHY: as above; the reader's English keeps the holiday's name.
    asker = BankedAsker(NO_SEASON, {"english": "Easter 2024"}, day)
    known = BankedAsker(day)

    foreign = link_when(
        "Ostern 2024", ("Ostern 2024",), WhoLink(), Household({}), asker, today=CHRISTMAS
    )
    english = link_when(
        "my birthday 2024",
        ("birthday 2024",),
        WhoLink(),
        Household({}),
        known,
        today=CHRISTMAS,
        lexicon=lexicon,
    )

    assert _days(foreign) == _days(english) == (date(2024, 4, 1), date(2024, 4, 1))
