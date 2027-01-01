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

from immich_memories.i18n import SUPPORTED_LOCALES, babel_locale
from immich_memories.i18n_places import country_code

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
LANGUAGES = tuple(dict.fromkeys(code.partition("-")[0] for code in SUPPORTED_LOCALES))
YEAR = re.compile(r"20[0-4]\d")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+")
# Sites write one name with either apostrophe.
_QUOTES = str.maketrans(dict.fromkeys("\u2019\u2018`\u00b4", "'"))


def plain(text: str) -> str:
    """The text in lower case, without its accents."""
    split = unicodedata.normalize("NFKD", text.translate(_QUOTES))
    return "".join(c for c in split if not unicodedata.combining(c)).lower()


# Noun, half, full. Keep compounds whole so titles retain the sign's spelling.
_DISTANCES = (
    ("marathon", "21 half halfmarathon", "42 full"),
    ("marathon", "semi demi semimarathon", "complet entier"),
    ("marathon", "halve", "hele"),
    ("marathon", "halb halbmarathon", "voll voller ganzer vollmarathon"),
    ("maratón", "media medio semimaratón", "completo"),
    ("maratona", "mezza", "completa intera"),
    ("maratona", "meia", "completa inteira"),
    ("maraton", "pół półmaraton", "pełny"),
    ("maraton", "půl půlmaraton", "celý plný"),
    ("maraton", "halv halvmaraton", "hel helmaraton"),
    ("марафон", "полу полумарафон", "полный"),
    ("マラソン", "ハーフ ハーフマラソン", "フル フルマラソン"),
    ("马拉松", "半程 半程马拉松", "全程 全程马拉松"),
    ("마라톤", "하프 하프마라톤", "풀 풀마라톤"),
    ("maratonas maratonu", "", ""),
)
MARATHON, HALF, FULL = (
    frozenset(plain(" ".join(column)).split()) for column in zip(*_DISTANCES, strict=True)
)
MARATHON |= frozenset(w for w in HALF | FULL if w.endswith(tuple(MARATHON)))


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
    """The big cities of the world by their names in the film languages, each with the time zone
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


def town_in(town: str, locale: str, country: str | None = None) -> str:
    """Spell this exact city in the film language. CLDR omits unchanged city names."""
    zone = _zones().get(plain(town))
    code = country_code(country or "")
    if not zone or (code and get_global("zone_territories").get(zone) != code):
        return town
    default = zone.rpartition("/")[2].replace("_", " ")
    return babel_locale(locale).time_zones.get(zone, {}).get("city") or default


@lru_cache(maxsize=1000)
def town_spellings(town: str) -> frozenset[str]:
    """A town and any other names CLDR gives it, in the same spelling as sign words."""
    zone = _zones().get(plain(town))
    if zone is None:
        return frozenset({plain(town)})
    own = get_official_languages(get_global("zone_territories").get(zone, ""), de_facto=True)
    names = (Locale(language).time_zones.get(zone, {}) for language in {*LANGUAGES, *own})
    default = zone.rpartition("/")[2].replace("_", " ")
    return frozenset(plain(name.get("city") or default) for name in names) | {plain(town)}


def town_words(names: Iterable[str]) -> frozenset[str]:
    """Every word a sign may use for these towns."""
    called = {each for name in names for each in town_spellings(name)}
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
