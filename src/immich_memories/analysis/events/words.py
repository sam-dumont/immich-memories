"""The words an event's name is made of, and how a sign's lettering is read into them."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from functools import lru_cache

from babel import Locale
from babel.core import get_global
from babel.languages import get_official_languages

HALF = frozenset({"half", "semi", "halve", "halb", "demi", "21"})
SMALL_WORDS = frozenset(
    {
        "la",
        "le",
        "les",
        "the",
        "de",
        "het",
        "der",
        "die",
        "das",
        "du",
        "des",
        "d",
        "l",
        "of",
        "van",
        "den",
        "el",
        "al",
        "di",
        "da",
        "do",
        "by",
        "a",
        "au",
        "aux",
        "in",
        "et",
        "en",
        "and",
        "y",
        "und",
    }
)
# The languages signs and event pages are read in, whatever the film's is.
LANGUAGES = ("en", "fr", "nl", "de", "es", "it", "pt")
YEAR = re.compile(r"20[0-4]\d")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+")
# Sites write one name with either apostrophe.
_QUOTES = str.maketrans(dict.fromkeys("\u2019\u2018`\u00b4", "'"))


def plain(text: str) -> str:
    """The text in lower case, without its accents."""
    split = unicodedata.normalize("NFKD", text.translate(_QUOTES))
    return "".join(c for c in split if not unicodedata.combining(c)).lower()


def words_of(line: str) -> tuple[str, ...]:
    """A line's words and numbers: "10.30KM" is ("10,30", "km"), and a number whose start was cut
    off ("·.30KM") is ("?", "km"), never 30."""
    text = re.sub(r"(?<!\d)[.,]\d+", " ? ", plain(line))
    found = re.findall(r"\?|" + _WORD.pattern, text)
    return tuple(word.replace(".", ",") if _NUMBER.fullmatch(word) else word for word in found)


def is_number(word: str) -> bool:
    return bool(_NUMBER.fullmatch(word))


@lru_cache(maxsize=1)
def _zones() -> dict[str, str]:
    """The big cities of the world by every name `LANGUAGES` have for them, each with the time zone
    that is called after it: that is where CLDR keeps the names of cities."""
    found = {
        plain(zone.rpartition("/")[2].replace("_", " ")): zone
        for zone in get_global("zone_territories")
    }
    for language in LANGUAGES:
        for zone, names in Locale(language).time_zones.items():
            if "city" in names:
                found.setdefault(plain(names["city"]), zone)
    return found


@lru_cache(maxsize=1000)
def _other_names(town: str) -> frozenset[str]:
    """What a big city is called in those languages and in its own; nothing for another town."""
    zone = _zones().get(plain(town))
    if zone is None:
        return frozenset()
    own = get_official_languages(get_global("zone_territories").get(zone, ""), de_facto=True)
    names = (Locale(language).time_zones.get(zone, {}) for language in {*LANGUAGES, *own})
    return frozenset(plain(name["city"]) for name in names if "city" in name)


def town_words(names: Iterable[str]) -> frozenset[str]:
    """Every word a sign may use for these towns."""
    called = {each for name in names for each in (name, *_other_names(name))}
    return frozenset(
        w for name in called for w in words_of(name) if len(w) > 3 and w not in SMALL_WORDS
    )


def is_town(word: str, towns: frozenset[str]) -> bool:
    """Whether a word on a sign is one of the towns, one letter in six misread at most."""
    if word in towns:
        return True
    return len(word) > 4 and any(
        len(town) > 4 and SequenceMatcher(None, word, town).ratio() >= 0.85 for town in towns
    )
