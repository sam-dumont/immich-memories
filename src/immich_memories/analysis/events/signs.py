"""The event a day's signs name, when several pictures agree on one clean name.

A name is clean when every word on that stretch of sign is accounted for: one event word
("trail"), the town, and small words. Anything left over may be a sponsor or half a slogan, so
the reading is dropped. A distance in place of the event word ("15 km of Oakford") counts when the
number is read whole.

Text on a sign names the thing it is written on, not the day (#1040), and that rule stands: a
banner alone never names an event. It is enough to ask about one: a search may prove it, and if
none does it is a question for the owner. The one exception to #1040 is several of the household's
own pictures, at different moments of one outing, carrying the same clean name; two different
clean names are a question again.

Only pictures that place the household there count: taken by a camera it uses, or showing one of
its people. A friend's forwarded picture shows where the friend was.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import chain

from immich_memories.analysis.events.words import (
    ARTICLES,
    COURSE_WORDS,
    EVENT_WORDS,
    HALF,
    QUALIFIERS,
    SMALL_WORDS,
    YEAR,
    is_number,
    is_town,
    town_words,
    words_of,
)

# A page, a screenshot or a bill, not a sign.
_WORDS_ON_A_SIGN = 40
_LINES_IN_A_NAME = 3
_WORDS_IN_A_NAME = 7
_PICTURES = 3
_MOMENTS = 2
_ONE_MOMENT = timedelta(minutes=10)


@dataclass(frozen=True)
class SignPicture:
    """One picture's signs: its lines from top to bottom, and whether it proves being there."""

    asset_id: str
    taken: datetime
    lines: tuple[str, ...]
    proves: bool = True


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
    town_names = set(towns)
    shown = town_words(town_names)
    persons = town_words(set(people))
    signs = _whole_numbers(
        [
            (picture, [words_of(line) for line in picture.lines])
            for picture in pictures
            if picture.proves and is_a_sign(picture.lines)
        ]
    )
    found, orders = _clean_names(signs, shown, persons)
    if not found:
        return None
    ranked = sorted(found, key=lambda key: (-len(found[key]), -len(key), sorted(key)))
    best = _fullest(ranked, found)
    seen = sorted(found[best].values(), key=lambda p: (p.taken, p.asset_id))
    rivals = [key for key in ranked if not (key <= best or key >= best)]
    agreed = len(seen) >= _PICTURES and _moments(seen) >= _MOMENTS and not rivals
    said = (word for _picture, lines in signs for line in lines for word in line)
    names = tuple(
        _written(min(orders[key], key=lambda r: (-orders[key][r], r)), town_names)
        for key in (best, *rivals[:2])
    )
    return SignName(names[0], agreed and length_stands(best, said), names)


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
        for reading in {r for r in stretches(lines) if _is_clean(r, towns, people)}:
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
    """The words on each proving picture's signs; a distance is one word, "20 km". A page of
    text says "start" for many reasons, so only a sign's counts."""
    signs = _whole_numbers(
        [(p, [words_of(line) for line in p.lines]) for p in pictures if p.proves]
    )
    return {
        picture.asset_id: frozenset(
            {
                word
                for line in lines
                for word in line
                if word not in COURSE_WORDS or is_a_sign(picture.lines)
            }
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
        for count in range(1, _LINES_IN_A_NAME + 1):
            if start + count <= len(lines):
                words = tuple(chain.from_iterable(lines[start : start + count]))
                yield tuple(w for w in words if not YEAR.fullmatch(w))


def _is_clean(reading: Reading, towns: frozenset[str], people: frozenset[str]) -> bool:
    if not 2 <= len(reading) <= _WORDS_IN_A_NAME or len(set(reading)) < len(reading):
        return False
    if reading[-1] in SMALL_WORDS or (reading[0] in SMALL_WORDS - ARTICLES):
        return False
    if any(is_number(word) for word in reading):
        return _is_a_distance_and_town(reading, towns)
    if sum(word in EVENT_WORDS for word in reading) != 1:
        return False
    rest = [w for w in reading if w not in EVENT_WORDS | QUALIFIERS | SMALL_WORDS]
    if rest and all(is_town(word, towns) for word in rest):
        return True
    return len(rest) == 1 and rest[0] not in people and _is_article_name_event(reading)


def _is_a_distance_and_town(reading: Reading, towns: frozenset[str]) -> bool:
    """ "15 km of Oakford": the one number on the sign, before anything else, and a town."""
    if sum(is_number(word) for word in reading) > 1:
        return False
    if not is_number(reading[0]) or reading[1] != "km":
        return False
    rest = [word for word in reading[2:] if word not in SMALL_WORDS]
    return len(rest) == 1 and is_town(rest[0], towns)


def _is_article_name_event(reading: Reading) -> bool:
    """ "La Something Trail": an article, one name and the event word, and nothing else."""
    if len(reading) != 3:
        return False
    article, name, event = reading
    return article in ARTICLES and event in EVENT_WORDS and len(name) > 3 and name.isalpha()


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
    if not any("marathon" in word for word in words):
        return True
    half = bool(said & HALF) or any(word.startswith("21,") for word in said)
    full = "42" in said or any(word.startswith("42,") for word in said)
    return half != full and half == bool(set(words) & HALF)


def _written(reading: Reading, towns: set[str]) -> str:
    """The name in capitals and small letters, its towns spelled as the map spells them."""
    spelled = {w: part for name in towns for part in name.split() for w in words_of(part)}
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
