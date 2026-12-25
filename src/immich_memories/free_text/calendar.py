"""Seasons and months a request names: the model says which one, code computes its dates.

A 4B model asked to date "this winter" answers no dates, or a summer that ends in September. It
does read which season the words name and which of them they mean, so that is all it is asked.
A season here is the calendar's (21 June to 22 September): someone who types "summer" means the
September beach too. The season films keep their three whole months (`build_season`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from immich_memories.free_text.reading import (
    Asker,
    ask_again_if_cut,
    choose,
    object_schema,
    question,
    words_of,
)
from immich_memories.memory_types.date_builders import build_month

SEASONS = ("spring", "summer", "autumn", "winter")
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# The first day of each northern season, the same every year: no astronomy. A season runs until
# the day before the next one, and the south has the opposite one on the same days.
_FIRST_DAYS = {"spring": (3, 20), "summer": (6, 21), "autumn": (9, 23), "winter": (12, 21)}
_NEITHER = "none"
_WITHIN = "within that season or month, of one year or of several"
_PART = "only a day, a week or a part of it"
_SINCE = "since then: from it until today"
_BETWEEN = "up to it, or from it to a different season or month"

_NAME = """Which season or month does the owner's request name, as the time its photos were taken
(name)? Answer none when it names neither. Which photos does it ask for (taken)? Return JSON."""
_WHICH = """The owner's request names {name} as the time its photos were taken. Which {name} does it
mean? Pick one. Reason first. Return JSON."""
_THIS, _LAST, _NEXT, _EVERY, _OF_A_YEAR = "this", "last", "next", "every", "of a year"

# "2023-2024", "2023/24": a pair of years written as one, which for a winter is one winter.
_YEAR_PAIR = re.compile(r"\b(\d{4})\s*[-/–]\s*(\d{4}|\d{2})\b")

_YEAR_IN_ENGLISH = """The owner's request may be in another language. Say in English when its photos were
taken: its time_words, with the in, during, since, from, to, until or before the request puts on them.
Keep the name of a day, a month or a holiday such as Christmas. Return JSON."""
_FROM = """The owner's request asks for photos from a year. Which ones? Pick one. Reason first. Return
JSON."""
_IN_IT = "the photos of that year"
_SINCE_IT = "the photos since that year: from it until today"
# The words that bound a year, or only stand around it. Any other word ("Easter", "week") means less
# than the whole year, which the dates question reads.
_COUNTED_YEAR = re.compile(r"\b(this|last|previous) year\b")
_OPEN_END = frozenset({"since", "onward", "onwards"})
_OPEN_START = frozenset({"until", "till", "to", "up", "before"})
_AROUND_A_YEAR = (
    _OPEN_END
    | _OPEN_START
    | frozenset(
        {"a", "all", "and", "at", "between", "by", "during", "for", "from", "in", "of", "on", "only",
         "photos", "taken", "the", "through", "throughout", "was", "were", "year", "years"}
    )
)  # fmt: skip

_NO_DATES = """The request's time_words gave no dates. What do they say about its photos? Pick one.
Reason first. Return JSON."""
# First, so it stands without a majority: a time nobody could date is never read as any time.
PARTICULAR = "a particular time: the photos were taken on, around, before or after it"
ANY_TIME = "any time: always, over the years, no particular time"
LOOK = "how the photos look: weather, light, day or night"


@dataclass(frozen=True)
class YearlyDays:
    """The same stretch of days of every year, by (month, day); it may cross New Year."""

    first: tuple[int, int]
    last: tuple[int, int]

    def holds(self, day: date) -> bool:
        """Whether the day falls in the stretch, whatever its year."""
        at = (day.month, day.day)
        if self.first <= self.last:
            return self.first <= at <= self.last
        return at >= self.first or at <= self.last

    def said(self) -> str:
        """The stretch in words: "21 June to 22 September"."""
        return " to ".join(f"{day} {MONTHS[month - 1]}" for month, day in (self.first, self.last))


@dataclass(frozen=True)
class CalendarSpan:
    """The days a named season or month covers: `yearly` alone is those days of every year."""

    start: date | None
    end: date | None
    yearly: YearlyDays | None
    rule: str


def named_span(
    request: str,
    when: Sequence[str],
    years: Sequence[int],
    asker: Asker,
    *,
    today: date,
    hemisphere: str,
    year_of: Callable[[], list[int]],
) -> CalendarSpan | None:
    """The season, the month or the bare year the request's time words name, dated by code; None
    when they name none, mean a part of it, run up to a season or to another one, or no two of
    three answers agree on which one.

    `year_of` dates the request when its year is counted rather than written ("two years ago").
    """
    name, taken = _name(request, when, asker)
    if name == _NEITHER:
        return _year_span(request, when, years, asker, today=today)
    if taken in (_PART, _BETWEEN):
        return None
    # A year on the page settles which one, with nothing to ask.
    which, votes = (_OF_A_YEAR, "a year you wrote") if years else _which(name, request, when, asker)
    if which is None:
        return None
    rule = f"the model read {name}, {which} ({votes}); code computed the days"
    if name in SEASONS:
        rule += f", {hemisphere}ern hemisphere"
    if which == _EVERY:
        return CalendarSpan(None, None, days_of(name, hemisphere), rule)
    if which == _OF_A_YEAR:
        meant = _written(request, years, name, hemisphere) if years else year_of()
        if not meant:
            return None
        span = _of_years(name, meant, hemisphere, rule)
    else:
        span = CalendarSpan(*_around(name, which, today, hemisphere), None, rule)
    if taken == _SINCE:
        return CalendarSpan(span.start, None, None, f"{rule}; since it")
    return span


def _year_span(
    request: str, when: Sequence[str], years: Sequence[int], asker: Asker, *, today: date
) -> CalendarSpan | None:
    """The days of a written year, of this or last year, or from the first to the last one
    written: closed at both ends unless the request says since it, until it or before it. The
    model only puts the time words in English; None when they name no year, or less than one
    ("Easter 2022")."""
    data = {"owner_request": request, "time_words": list(when)}
    got = ask_again_if_cut(
        asker,
        question(_YEAR_IN_ENGLISH, data),
        object_schema(english={"type": "string", "maxLength": 80}),
        max_tokens=60,
    )
    if got is None:
        return None
    answer = english = str(got["english"]).lower()
    if not years:
        counted = _COUNTED_YEAR.search(english)
        if counted is None:
            return None
        years = [today.year - (counted[1] != "this")]
        english = english.replace(counted[0], "year")
    said = set(re.findall(r"[^\W\d_]+", english))
    # The answer may repeat what the photos show ("the garden during 2020").
    said -= set(words_of(request)) - {word for span in when for word in words_of(span)}
    said |= _AROUND_A_YEAR.intersection(words_of(english))
    if said - _AROUND_A_YEAR:
        return None
    written = _with_pair(request, years)
    start, end = date(written[0], 1, 1), date(written[-1], 12, 31)
    rule = f'a year, read as "{answer}"; code computed the days'
    if len(written) > 1:
        return CalendarSpan(start, end, None, rule)
    if said & _OPEN_END or ("from" in said and _since(request, asker)):
        return CalendarSpan(start, None, None, rule)
    if "before" in said:
        return CalendarSpan(None, start - timedelta(days=1), None, rule)
    return CalendarSpan(None if said & _OPEN_START else start, end, None, rule)


def _since(request: str, asker: Asker) -> bool:
    # "Photos from 2024" are that year's, "from 2024 on" every one since.
    picked, _ = choose(asker, _FROM, {"owner_request": request}, [_IN_IT, _SINCE_IT])
    return picked == _SINCE_IT


def _with_pair(request: str, years: Sequence[int]) -> list[int]:
    """The years written, with a two-digit second one ("2019-21")."""
    pair = _YEAR_PAIR.search(request)
    if pair is None or len(pair[2]) == 4:
        return sorted(years)
    first = int(pair[1])
    second = first // 100 * 100 + int(pair[2])
    return sorted({*years, second}) if second > first else sorted(years)


def _name(request: str, when: Sequence[str], asker: Asker) -> tuple[str, str]:
    got = ask_again_if_cut(
        asker,
        question(_NAME, {"owner_request": request, "time_words": list(when)}),
        object_schema(
            name={"type": "string", "enum": [*SEASONS, *MONTHS, _NEITHER]},
            taken={"type": "string", "enum": [_WITHIN, _PART, _SINCE, _BETWEEN]},
        ),
        max_tokens=60,
    )
    return (str(got["name"]), str(got["taken"])) if got is not None else (_NEITHER, _WITHIN)


def _which(name: str, request: str, when: Sequence[str], asker: Asker) -> tuple[str | None, str]:
    meaning = {
        f"{name} in general, any year: it says only {name}": _EVERY,
        f"this {name}": _THIS,
        f"last {name}, the most recent one": _LAST,
        f"next {name}": _NEXT,
        f"{name} of last year, or of some years ago: it counts in years": _OF_A_YEAR,
    }
    data = {"owner_request": request, "time_words": list(when)}
    picked, votes = choose(asker, _WHICH.format(name=name), data, list(meaning))
    agreed = meaning[picked] if votes[picked] >= 2 else None
    return agreed, f"{votes[picked]}/3"


def _days(name: str, year: int, hemisphere: str) -> tuple[date, date]:
    """The days of a season or month of `year`: a season that crosses New Year is the one that
    begins in `year`."""
    if name in MONTHS:
        month = build_month(MONTHS.index(name) + 1, year)
        return month.start.date(), month.end.date()
    northern = SEASONS.index(name) + (2 if hemisphere == "south" else 0)
    start = date(year, *_FIRST_DAYS[SEASONS[northern % 4]])
    after = date(year, *_FIRST_DAYS[SEASONS[(northern + 1) % 4]])
    if after < start:
        after = after.replace(year=year + 1)
    return start, after - timedelta(days=1)


def _around(name: str, which: str, today: date, hemisphere: str) -> tuple[date, date]:
    """This: the latest that has begun, since photos of a coming one don't exist. Last: the latest
    that is over. Next: the first that has not begun."""
    around = [_days(name, today.year + shift, hemisphere) for shift in (-2, -1, 0, 1)]
    if which == _NEXT:
        return next(days for days in around if days[0] > today)
    if which == _LAST:
        return [days for days in around if days[1] < today][-1]
    return [days for days in around if days[0] <= today][-1]


def days_of(name: str, hemisphere: str) -> YearlyDays:
    """The days a season or a month name covers in every year, 29 February included."""
    # 2000 is a leap year, so February runs to its last possible day.
    start, end = _days(name, 2000, hemisphere)
    return YearlyDays((start.month, start.day), (end.month, end.day))


def _written(request: str, years: Sequence[int], name: str, hemisphere: str) -> list[int]:
    """The first and last year written, a two-digit second year included ("2019-21"); one year
    when the pair names a single season across New Year ("winter 2023-2024")."""
    found = _with_pair(request, years)
    if _YEAR_PAIR.search(request) and found[-1] == found[0] + 1:
        start, end = _days(name, found[0], hemisphere)
        if start.year != end.year:
            return found[:1]
    return found


def _of_years(name: str, years: Sequence[int], hemisphere: str, rule: str) -> CalendarSpan:
    start, last = _days(name, years[0], hemisphere)
    if len(years) == 1:
        return CalendarSpan(start, last, None, rule)
    end = _days(name, years[-1], hemisphere)[1]
    yearly = days_of(name, hemisphere)
    return CalendarSpan(start, end, yearly, f"{rule}, every year from {years[0]} to {years[-1]}")


def meaning_of_undated(request: str, words: Sequence[str], asker: Asker) -> tuple[str, int]:
    """What time words that gave no dates say, and the votes for it: `PARTICULAR`, `ANY_TIME`
    or `LOOK`."""
    picked, votes = choose(
        asker,
        _NO_DATES,
        {"owner_request": request, "time_words": list(words)},
        [PARTICULAR, ANY_TIME, LOOK],
    )
    return picked, votes[picked]
