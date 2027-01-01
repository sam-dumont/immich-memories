"""Whether a page proves an event: this day's date, the place and the name, close together.

A calendar page holds a hundred dates and towns. The three have to stand within a few lines of
each other, or the page says nothing about this day.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from functools import lru_cache

from babel.dates import get_month_names

from immich_memories.analysis.events.words import (
    LANGUAGES,
    SMALL_WORDS,
    plain,
    town_words,
    words_of,
)

# Letters between the name and the date or the place, and between the name's own words.
_NEAR = 400
_BETWEEN = 20


@lru_cache(maxsize=12)
def _month(number: int) -> str:
    """The month under every name those languages have for it, short ones too."""
    names = {
        plain(get_month_names(width, locale=language)[number]).rstrip(".")
        for language in LANGUAGES
        for width in ("wide", "abbreviated")
    }
    return f"(?:{'|'.join(sorted(names, key=len, reverse=True))})"


def dates_on(text: str, day: date) -> list[int]:
    """Where in this plain text the day is written, a range that holds it included. A date
    without a year counts when the year stands somewhere on the page."""
    d, m, y = day.day, day.month, day.year
    month = _month(m)
    year = r"(?:\s*,?\s*(?P<year>20\d\d))?"
    whole = [
        rf"(?<!\d)0?{d}(?:er|e|st|nd|rd|th|\.)?\s*(?:de\s+|of\s+)?{month}\b\.?{year}",
        rf"\b{month}\b\.?\s*0?{d}(?:st|nd|rd|th)?(?!\d){year}",
        rf"(?<!\d)0?{d}\s*[./-]\s*0?{m}\s*[./-]\s*(?P<year>(?:20)?{y % 100:02d})(?!\d)",
        rf"(?<!\d)(?P<year>{y})-{m:02d}-{d:02d}(?!\d)",
    ]
    found = []

    def edition_before(at: int) -> bool:
        # A heading may introduce an undated calendar row. A year after the
        # row (often the site's copyright notice) cannot assign it an edition.
        years = re.findall(r"\b20\d{2}\b", text[max(0, at - _NEAR) : at])
        return bool(years and years[-1] == str(y))

    for pattern in whole:
        for match in re.finditer(pattern, text):
            said = match.group("year")
            if said in {str(y), str(y)[2:]} or (said is None and edition_before(match.start())):
                found.append(match.start())
    spans = re.finditer(
        rf"(?<!\d)(\d\d?)\s*(?:-|–|au|tot|t/m|bis|to|en|et|and|&)\s*(\d\d?)\s+{month}\b\.?{year}",
        text,
    )
    for match in spans:
        inside = int(match.group(1)) <= d <= int(match.group(2)) <= int(match.group(1)) + 14
        if inside and (match.group("year") or (edition_before(match.start()) and str(y))) == str(y):
            found.append(match.start())
    return sorted(set(found))


def proves(page: str, *, name: str, day: date, places: Iterable[str]) -> bool:
    """Whether this page says the event was on this day and at one of these places: the day
    beside one mention of the name, a place beside one."""
    text = plain(page)
    said = _mentions(text, name)
    when = dates_on(text, day)
    where = [
        match.start()
        for town in town_words(places)
        for match in re.finditer(rf"\b{re.escape(town)}", text)
    ]
    return _side_by_side(said, when) and _side_by_side(said, where)


def _mentions(text: str, name: str) -> list[int]:
    """Where the name's own words stand together, whatever small words a page puts between."""
    words = [w for w in dict.fromkeys(words_of(name)) if len(w) > 2 and w not in SMALL_WORDS]
    if not words:
        return []
    # A page may write "10.30" where the name has "10,30".
    spelled = [re.escape(word).replace(",", "[.,]") for word in words]
    room = len(name) + _BETWEEN
    return [
        match.start()
        for match in re.finditer(spelled[0], text)
        if all(
            re.search(word, text[max(0, match.start() - room) : match.start() + room])
            for word in spelled[1:]
        )
    ]


def _side_by_side(some: list[int], others: list[int]) -> bool:
    return any(abs(one - other) <= _NEAR for one in some for other in others)
