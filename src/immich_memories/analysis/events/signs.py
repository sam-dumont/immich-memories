"""The event a day's signs name, when several pictures agree on one clean name.

No list says which words an event's name is made of. Four things do, whatever was held and in
whatever language: the name stands with the year of the day, as no shop's or trail's does; it
holds the town and one more word; several of the household's own pictures carry it, at different
moments of one outing; and by their captions those pictures show an event (a start number, a
finish, a race, a festival), the name being on one that does. Where nothing is captioned, a sign
with the year speaks for itself. Two different names, or one that too few pictures carry, are a
question for the owner. A day that shows no event has no name at all.

Text on a sign names the thing it is written on, not the day (#1040), and that rule stands: a
banner alone never names an event.

Only pictures that place the household there count: taken by a camera it uses, or showing one of
its people. A friend's forwarded picture shows where the friend was.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import chain

from babel.dates import get_month_names

from immich_memories.analysis.events.words import (
    FULL,
    HALF,
    LANGUAGES,
    MARATHON,
    SMALL_WORDS,
    YEAR,
    is_number,
    is_town,
    plain,
    town_words,
    words_of,
)
from immich_memories.tracks.events import EventShot, event_kind

# A page, a screenshot or a bill, not a sign.
_WORDS_ON_A_SIGN = 40
_LINES_ON_A_SIGN = 3
_LINES_IN_A_NAME = 2
_WORDS_IN_A_NAME = 7
_PICTURES = 3
_MOMENTS = 2
_ONE_MOMENT = timedelta(minutes=10)


@dataclass(frozen=True)
class SignPicture:
    """One picture's signs: its lines from top to bottom, and whether it proves being there. Then
    what its caption says of an event, and whether it has one."""

    asset_id: str
    taken: datetime
    lines: tuple[str, ...]
    proves: bool = True
    shows: EventShot | None = None
    captioned: bool = False
    crowd_at: str | None = None

    @property
    def is_of_an_event(self) -> bool:
        if self.captioned:
            return self.shows is not None
        year = str(self.taken.year)
        return self.proves and is_a_sign(self.lines) and any(year in line for line in self.lines)


@dataclass(frozen=True)
class SignName:
    """A name the signs give. Only a sure one goes in a film."""

    name: str
    sure: bool
    # Every clean name on the signs, this one first: two different ones are a question.
    names: tuple[str, ...]


Reading = tuple[str, ...]


def is_a_sign(lines: Iterable[str]) -> bool:
    """Whether a picture's lettering is a sign's, not a page's."""
    return sum(len(line.split()) for line in lines) <= _WORDS_ON_A_SIGN


def name_on_signs(
    pictures: Iterable[SignPicture], towns: Iterable[str], people: Iterable[str] = ()
) -> SignName | None:
    """The name most of these pictures' signs carry, sure only when enough of them agree, or
    None. `people` are never part of one."""
    pictures = tuple(pictures)
    if not any(picture.is_of_an_event for picture in pictures):
        return None
    town_names = tuple(dict.fromkeys(towns))
    shown = town_words(town_names)
    persons = town_words(people)
    signs = _whole_numbers(
        [
            (picture, [words_of(_undated(line)) for line in picture.lines])
            for picture in pictures
            if picture.proves and is_a_sign(picture.lines)
        ]
    )
    found, orders = _clean_names(signs, shown, persons)
    if not found:
        return None
    ranked = sorted(found, key=lambda key: (-len(found[key]), -len(key), sorted(key)))
    best = _fullest(ranked, found)
    rivals = [key for key in ranked if not (key <= best or key >= best)]
    agreed = not rivals and shows_an_event(pictures) and _agree(found[best].values())
    said = (word for _picture, lines in signs for line in lines for word in line)
    names = tuple(
        _written(min(orders[key], key=lambda r: (-orders[key][r], r)), town_names)
        for key in (best, *rivals[:2])
    )
    return SignName(names[0], agreed and length_stands(best, said), names)


def repeated_banners(
    pictures: Sequence[SignPicture], towns: Sequence[str], people: Sequence[str]
) -> tuple[str, ...]:
    """A repeated town or event name worth checking against a page, never proof by itself."""
    shown, persons = town_words(towns), town_words(people)
    seen: dict[Reading, set[str]] = defaultdict(set)
    for picture in pictures:
        if not (picture.proves and picture.is_of_an_event and is_a_sign(picture.lines)):
            continue
        years = set(YEAR.findall(" ".join(picture.lines)))
        if years - {str(picture.taken.year)}:
            continue
        for reading in stretches([words_of(line) for line in picture.lines]):
            if _is_clean(reading, shown, persons, allow_kind=True):
                seen[reading].add(picture.asset_id)
    return tuple(_written(r, towns) for r, ids in seen.items() if len(ids) >= 2)


def _agree(carrying: Iterable[SignPicture]) -> bool:
    """Whether the pictures that carry a name are enough, and one of them shows the event."""
    seen = sorted(carrying, key=lambda p: (p.taken, p.asset_id))
    return (
        len(seen) >= _PICTURES
        and _moments(seen) >= _MOMENTS
        and any(picture.is_of_an_event for picture in seen)
    )


_Named = dict[frozenset[str], dict[str, SignPicture]]


def _clean_names(
    signs: Iterable[tuple[SignPicture, list[Reading]]],
    towns: frozenset[str],
    people: frozenset[str],
) -> tuple[_Named, dict[frozenset[str], Counter[Reading]]]:
    """Every clean name, the pictures that show it, and the ways it is written."""
    found: _Named = defaultdict(dict)
    orders: dict[frozenset[str], Counter[Reading]] = defaultdict(Counter)
    for picture, lines in signs:
        for reading in _names_on(lines, str(picture.taken.year), towns, people):
            key = _key(reading, towns)
            found[key][picture.asset_id] = picture
            orders[key][reading] += 1
    return found, orders


def _fullest(ranked: Sequence[frozenset[str]], found: _Named) -> frozenset[str]:
    """The name most pictures show, or a fuller one that enough of them show too."""
    best = ranked[0]
    for key in ranked[1:]:
        if key > best and len(found[key]) >= _PICTURES:
            best = key
    return best


def words_by_picture(pictures: Iterable[SignPicture]) -> dict[str, frozenset[str]]:
    """The words on each proving picture's signs; a distance is one word, "20 km"."""
    signs = _whole_numbers(
        [
            (p, [words_of(line) for line in p.lines])
            for p in pictures
            if p.proves and is_a_sign(p.lines)
        ]
    )
    return {
        picture.asset_id: frozenset(
            set(chain.from_iterable(lines))
            | {
                f"{number} km"
                for line in lines
                for number, unit in zip(line, line[1:], strict=False)
                if is_number(number) and unit == "km"
            }
        )
        for picture, lines in signs
    }


def _whole_numbers(
    signs: list[tuple[SignPicture, list[Reading]]],
) -> list[tuple[SignPicture, list[Reading]]]:
    """The signs with a cut-off distance marked unread: "30 km" where others say "10,30 km", and
    any "0 km"."""
    tails = {"0"} | {
        word.split(",")[1] for _p, lines in signs for line in lines for word in line if "," in word
    }
    return [
        (picture, [tuple("?" if word in tails else word for word in line) for line in lines])
        for picture, lines in signs
    ]


def stretches(lines: Sequence[Reading]) -> Iterable[Reading]:
    """Every run of one to three lines, one below the other, as one reading."""
    for start in range(len(lines)):
        for count in range(1, _LINES_ON_A_SIGN + 1):
            if start + count <= len(lines):
                words = tuple(chain.from_iterable(lines[start : start + count]))
                yield tuple(w for w in words if not YEAR.fullmatch(w))


def shows_an_event(pictures: Iterable[SignPicture]) -> bool:
    """Whether enough of the household's pictures show one."""
    return sum(picture.is_of_an_event for picture in pictures) >= _PICTURES


def _names_on(
    lines: Sequence[Reading], year: str, towns: frozenset[str], people: frozenset[str]
) -> set[Reading]:
    """What a sign says with this year: the line that holds a town and one more word, or two such
    lines together where none does, with the year on them or right beside."""
    for count in range(1, _LINES_IN_A_NAME + 1):
        found = set()
        for start in range(len(lines) - count + 1):
            beside = lines[max(0, start - 1) : start + count + 1]
            reading = tuple(w for line in lines[start : start + count] for w in line if w != year)
            if any(year in line for line in beside) and _is_clean(reading, towns, people):
                found.add(reading)
        if found:
            return found
    return set()


def _is_clean(
    reading: Reading, towns: frozenset[str], people: frozenset[str], *, allow_kind: bool = False
) -> bool:
    """A town and at least one more word or a distance; no person, and no other number."""
    if not 2 <= len(reading) <= _WORDS_IN_A_NAME or len(set(reading)) < len(reading):
        return False
    if reading[-1] in SMALL_WORDS or "?" in reading:
        return False
    if any(
        is_number(word) and after != "km"
        for word, after in zip(reading, (*reading[1:], ""), strict=True)
    ):
        return False
    said = [word for word in reading if word not in SMALL_WORDS and not is_number(word)]
    rest = [word for word in said if not is_town(word, towns)]
    if not rest or people & set(rest):
        return False
    if len(rest) < len(said):
        return True
    # Only for a cross-check. The page must provide the missing town and the date.
    return allow_kind and len(rest) >= 2 and bool(event_kind(" ".join(rest)))


@lru_cache(maxsize=1)
def _dates() -> re.Pattern[str]:
    """A day and a month without their year, in every language signs are read in."""
    months = {
        plain(name).rstrip(".")
        for language in LANGUAGES
        for width in ("wide", "abbreviated")
        for name in get_month_names(width, locale=language).values()
    }
    month = "(?:" + "|".join(sorted(map(re.escape, months), key=len, reverse=True)) + ")"
    day = r"\d{1,2}(?:st|nd|rd|th|er|e)?"
    return re.compile(
        rf"\b{day}\W*{month}\b|\b{month}\W*{day}\b|\b\d{{1,2}}[./-]\d{{1,2}}(?=[./-](?:20)?\d\d\b)"
    )


def _undated(line: str) -> str:
    return _dates().sub(" ", plain(line))


def _key(reading: Reading, towns: frozenset[str]) -> frozenset[str]:
    """The same name in any word order, and with a town misread or in another language."""
    return frozenset(
        "a town" if is_town(word, towns) else word for word in reading if word not in SMALL_WORDS
    )


def _moments(pictures: Sequence[SignPicture]) -> int:
    count, last = 0, None
    for picture in pictures:
        if last is None or picture.taken - last >= _ONE_MOMENT:
            count, last = count + 1, picture.taken
    return count


def length_stands(name: Iterable[str], shown: Iterable[str]) -> bool:
    """Whether the distance a name claims was shown there. "20 km" must be read on a sign, and a
    marathon day has a half and a full one, so "marathon" is a claim too."""
    words, said = tuple(name), set(shown)
    for number, unit in zip(words, words[1:], strict=False):
        if is_number(number) and unit == "km" and number not in said and f"{number} km" not in said:
            return False
    if MARATHON.isdisjoint(words):
        return True
    half = bool(said & HALF) or any(word.startswith("21,") for word in said)
    full = bool(said & FULL) or any(word.startswith("42,") for word in said)
    return half != full and half == bool(set(words) & HALF)


def _written(reading: Reading, towns: Sequence[str]) -> str:
    """The name in capitals and small letters, its towns spelled as the map spells them; the
    first of two towns that spell a word differently."""
    spelled: dict[str, str] = {}
    for part in (part for name in towns for part in name.split()):
        for word in words_of(part):
            spelled.setdefault(word, part)
    known = town_words(towns)
    written = []
    for place, word in enumerate(reading):
        if word in spelled:
            written.append(spelled[word])
        elif word in known:
            # A town's short form is letters; its name in another language is a word.
            written.append(word.upper() if len(word) <= 3 else word.capitalize())
        elif near := next((t for t in spelled if is_town(word, frozenset({t}))), None):
            written.append(spelled[near])
        else:
            as_read = word in SMALL_WORDS or word == "km"
            written.append(word if place and as_read else word.capitalize())
    return " ".join(written)
