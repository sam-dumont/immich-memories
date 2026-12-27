"""The places a start or finish sign names: "Farhampton Oakford" over the word FINISH.

Such an event is called by its places and has no word like "trail" to know it by. The reading is
a question, or a search's words; it never names a film.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from immich_memories.analysis.events.signs import SignPicture, is_a_sign, stretches
from immich_memories.analysis.events.words import (
    COURSE_WORDS,
    EVENT_WORDS,
    QUALIFIERS,
    SMALL_WORDS,
    town_words,
    words_of,
)

# A place's own spelling, and whether it is near the outing; None for a word that is no place.
FindPlace = Callable[[str], "tuple[str, bool] | None"]

_READINGS_TRIED = 15
_NOT_A_PLACE = COURSE_WORDS | EVENT_WORDS | QUALIFIERS | SMALL_WORDS
# A departure board says "depart" beside towns too, and a time for each; a race clock has seconds.
_TIME_OF_DAY = re.compile(r"(?<![\d:.])\d{1,2}[:h]\d{2}(?![\d:.])")


@dataclass(frozen=True)
class StartSign:
    """The places in the order the sign gives them, and how many pictures show them so."""

    places: tuple[str, ...] = ()
    pictures: int = 0


def places_on_start_signs(
    pictures: Iterable[SignPicture], find: FindPlace, people: Iterable[str] = ()
) -> StartSign:
    """Two places or more, one below or beside the other, on a sign that says start or finish.
    One of them must be near the outing. The reading most pictures show wins."""
    persons = town_words(set(people))
    shown: Counter[tuple[str, ...]] = Counter()
    for picture in pictures:
        if picture.proves and _is_a_start_sign(picture.lines):
            shown.update(_candidates(picture.lines, persons))
    place_of = lru_cache(maxsize=None)(find)
    for reading in sorted(shown, key=lambda r: (-shown[r], -len(r), r))[:_READINGS_TRIED]:
        places = [found for word in reading if (found := place_of(word))]
        if len(places) == len(reading) and any(near for _name, near in places):
            return StartSign(tuple(name for name, _near in places), shown[reading])
    return StartSign()


def _is_a_start_sign(lines: Sequence[str]) -> bool:
    return (
        is_a_sign(lines)
        and any(word in COURSE_WORDS for line in lines for word in words_of(line))
        and not any(_TIME_OF_DAY.search(line) for line in lines)
    )


def _candidates(lines: Sequence[str], people: frozenset[str]) -> set[tuple[str, ...]]:
    read = [tuple(w for w in words_of(line) if w not in COURSE_WORDS) for line in lines]
    return {
        reading
        for reading in stretches([line for line in read if line])
        if len(set(reading)) >= 2
        and not any(one == other for one, other in zip(reading, reading[1:], strict=False))
        and all(
            len(word) > 3 and word.isalpha() and word not in _NOT_A_PLACE and word not in people
            for word in reading
        )
    }
