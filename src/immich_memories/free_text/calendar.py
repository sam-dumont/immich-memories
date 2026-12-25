"""Seasons and months a request names: the model says which one, code computes its dates.

A 4B model asked to date "this winter" answers no dates, or a summer that ends in September. It
does read which season the words name and which of them they mean, so that is all it is asked.
The days are the season films' own (`build_season`), so a film asked for in a sentence covers
the days `--season` would.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from immich_memories.free_text.reading import (
    Asker,
    ask_again_if_cut,
    choose,
    object_schema,
    question,
)
from immich_memories.memory_types.date_builders import build_month, build_season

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

_NO_DATES = """The request's time_words gave no dates. What do they say about its photos? Pick one.
Reason first. Return JSON."""
# First, so it stands without a majority: a time nobody could date is never read as any time.
PARTICULAR = "a particular time: the photos were taken on, around, before or after it"
ANY_TIME = "any time: always, over the years, no particular time"
LOOK = "how the photos look: weather, light, day or night"


@dataclass(frozen=True)
class CalendarSpan:
    """The days a named season or month covers: `months` alone is those months every year."""

    start: date | None
    end: date | None
    months: tuple[int, ...]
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
    """The season or month the request's time words name, dated by code; None when they name
    none, mean a part of it, run up to it or to another one, or no two of three answers agree on which one.

    `year_of` dates the request when its year is counted rather than written ("two years ago").
    """
    name, taken = _name(request, when, asker)
    if name == _NEITHER or taken in (_PART, _BETWEEN):
        return None
    # A year on the page settles which one, with nothing to ask.
    which, votes = (_OF_A_YEAR, "a year you wrote") if years else _which(name, request, when, asker)
    if which is None:
        return None
    rule = f"the model read {name}, {which} ({votes}); code computed the days"
    if name in SEASONS:
        rule += f", {hemisphere}ern hemisphere"
    if which == _EVERY:
        return CalendarSpan(None, None, months_of(name, hemisphere), rule)
    if which == _OF_A_YEAR:
        meant = _written(request, years, name, hemisphere) if years else year_of()
        if not meant:
            return None
        span = _of_years(name, meant, hemisphere, rule)
    else:
        span = CalendarSpan(*_around(name, which, today, hemisphere), (), rule)
    if taken == _SINCE:
        return CalendarSpan(span.start, None, (), f"{rule}; since it")
    return span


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
    begins in `year`, as `--season winter --year` films it."""
    span = (
        build_season(name, year, hemisphere)
        if name in SEASONS
        else build_month(MONTHS.index(name) + 1, year)
    )
    return span.start.date(), span.end.date()


def _around(name: str, which: str, today: date, hemisphere: str) -> tuple[date, date]:
    """This: the latest that has begun, since photos of a coming one don't exist. Last: the latest
    that is over. Next: the first that has not begun."""
    around = [_days(name, today.year + shift, hemisphere) for shift in (-2, -1, 0, 1)]
    if which == _NEXT:
        return next(days for days in around if days[0] > today)
    if which == _LAST:
        return [days for days in around if days[1] < today][-1]
    return [days for days in around if days[0] <= today][-1]


def months_of(name: str, hemisphere: str) -> tuple[int, ...]:
    """The months a season or a month name covers, in calendar order."""
    if name in MONTHS:
        return (MONTHS.index(name) + 1,)
    first = _days(name, 2000, hemisphere)[0].month
    return tuple(sorted((first - 1 + step) % 12 + 1 for step in range(3)))


def _written(request: str, years: Sequence[int], name: str, hemisphere: str) -> list[int]:
    """The first and last year written, a two-digit second year included ("2019-21"); one year
    when the pair names a single season across New Year ("winter 2023-2024")."""
    found = sorted(years)
    pair = _YEAR_PAIR.search(request)
    if pair is None:
        return found
    first = int(pair[1])
    second = int(pair[2]) if len(pair[2]) == 4 else first // 100 * 100 + int(pair[2])
    start, end = _days(name, first, hemisphere)
    if second == first + 1 and start.year != end.year:
        return [first]
    return sorted({*found, second})


def _of_years(name: str, years: Sequence[int], hemisphere: str, rule: str) -> CalendarSpan:
    start, last = _days(name, years[0], hemisphere)
    if len(years) == 1:
        return CalendarSpan(start, last, (), rule)
    end = _days(name, years[-1], hemisphere)[1]
    months = months_of(name, hemisphere)
    return CalendarSpan(start, end, months, f"{rule}, every year from {years[0]} to {years[-1]}")


def months_said(months: Sequence[int]) -> str:
    """The months in words, in the order a season runs: "December, January, February"."""
    # A run across New Year starts after the gap: {1, 2, 12} is December, January, February.
    first = next((month for month in months if (month - 2) % 12 + 1 not in months), 1)
    run = sorted(months, key=lambda month: (month - first) % 12)
    return ", ".join(MONTHS[month - 1] for month in run)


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
