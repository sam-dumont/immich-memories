"""When several sessions of a public event in one year need a day in the title."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from datetime import date
from functools import lru_cache

from babel.dates import get_month_names

from immich_memories.analysis.events.words import LANGUAGES, plain

# A calendar can advertise its rhythm before listing dates. A newsletter has one too.
_SERIES = re.compile(
    r"\b(?:(?:weekly|fortnightly|monthly) (?:rides?|runs?|events?|sessions?|races?)"
    r"|(?:every|each) (?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|(?:chaque|tous les) (?:semaine|mois|lundis?|mardis?|mercredis?|jeudis?|vendredis?|samedis?|dimanches?)"
    r"|(?:[2-9]|[1-9]\d|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r" (?:[a-z]+ )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:s| evenings| mornings))\b"
)
_DATE = re.compile(
    r"\b(?:(20\d\d)-(\d\d)-(\d\d)|(\d{1,2})[./-](\d{1,2})[./-](20\d\d)"
    r"|(\d{1,2})(?:er|st|nd|rd|th|\.)? ([^\W\d_]+)\.? (20\d\d)"
    r"|([^\W\d_]+) (\d{1,2})(?:st|nd|rd|th)?,? (20\d\d))\b"
)
_SPAN = re.compile(r"(?:-|–|—|au|to|through|tot|bis)")


@lru_cache(maxsize=1)
def _months() -> dict[str, int]:
    return {
        plain(name).rstrip("."): number
        for language in LANGUAGES
        for width in ("wide", "abbreviated")
        for number, name in get_month_names(width, locale=language).items()
    }


def _parsed(match: re.Match[str]) -> date:
    for year, month, day in ((1, 2, 3), (6, 5, 4), (9, 8, 7), (12, 10, 11)):
        if match[year]:
            which = match[month]
            number = int(which) if which.isdecimal() else _months()[which]
            return date(int(match[year]), number, int(match[day]))
    raise ValueError


def sessions(entry: str) -> Iterator[date]:
    """Read individual sessions, skipping both full and abbreviated date ranges."""
    parts = list(_DATE.finditer(entry))
    # Neither endpoint of a span is evidence for two sessions.
    skip: set[int] = set()
    for i, (a, b) in enumerate(zip(parts, parts[1:], strict=False)):
        if _SPAN.fullmatch(entry[a.end() : b.start()].strip()):
            skip.update((i, i + 1))
    for i, part in enumerate(parts):
        if i not in skip and not re.search(
            r"\b\d{1,2}\s*(?:-|–|—|au|to|through|tot|bis)\s*$", entry[: part.start()]
        ):
            try:
                yield _parsed(part)
            except (ValueError, KeyError):
                continue


def multiple_dates(day: date, entries: Iterable[str]) -> bool:
    """A repeated date or a new annual edition is still just one session per year."""
    seen = {day.year: day}
    for entry in entries:
        if _SERIES.search(entry):
            return True
        for when in sessions(entry):
            if seen.setdefault(when.year, when) != when:
                return True
    return False
