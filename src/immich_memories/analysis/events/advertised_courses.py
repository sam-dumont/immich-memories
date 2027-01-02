"""The lengths on a sign or programme, in metres. Only a list can share a unit."""

from __future__ import annotations

import re
from collections.abc import Iterator

from immich_memories.analysis.events.words import HALF, MARATHON, plain, words_of

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_UNIT = re.compile(r"\s*(?:km?|kilomet(?:re|er)s?)\b(?!\s*(?:/\s*h|per hour))")
_SEPARATOR = re.compile(r"\s*(?:[/,–—+&-]|and|or|et|ou|en|of|und|oder)\s*")
# A date, clock or race number is not part of the list that follows it.
_SKIP = re.compile(
    r"\b(?:\d{1,2}[./-]\d{1,2}[./-]20\d\d|20\d\d-\d\d-\d\d)\b|\b\d{1,2}[:h]\d{2}\b"
    r"|(?:\b(?:bib|dossard|startnummer)\s*:?\s*|#)\d+\b"
)


def _lengths(text: str) -> Iterator[float]:
    pending: list[float] = []
    end = 0
    for match in _NUMBER.finditer(text):
        gap = text[end : match.start()]
        if not _SEPARATOR.fullmatch(gap):
            pending.clear()
        end = match.end()
        if len(match[0]) > 8 or (gap and gap[-1].isalpha()):
            continue
        km = float(match[0].replace(",", "."))
        if not km or 1900 <= km <= 2100:
            continue
        pending.append(km * 1000)
        if _UNIT.match(text, end):
            yield from pending
            pending.clear()


def advertised_courses(text: str, sport: str = "") -> tuple[float, ...]:
    """Distinct distances offered on the same sign or in the same event entry."""
    lengths = set(_lengths(_SKIP.sub(" ", plain(text))))
    if sport != "running":
        return tuple(sorted(lengths))
    words = words_of(text)
    for i, word in enumerate(words):
        if word in MARATHON:
            half = word in HALF or (i and words[i - 1] in HALF)
            nominal = 21097.5 if half else 42195.0
            # A programme can say the same length twice, e.g. "half marathon 21.1 km".
            if not any(abs(m - nominal) < 200 for m in lengths):
                lengths.add(nominal)
    return tuple(sorted(lengths))
