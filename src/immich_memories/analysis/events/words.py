"""The words an event's name is made of, and how a sign's lettering is read into them."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

# Words that say an event is one. "Tour", "run" and "ride" are left out: a bus tour and a
# sponsor's slogan use them too.
EVENT_WORDS = frozenset(
    [
        "marathon",
        "trail",
        "ultratrail",
        "triathlon",
        "triatlon",
        "duathlon",
        "ironman",
        "ekiden",
        "criterium",
        "crit",
        "gravel",
        "cyclosportive",
        "cyclo",
        "granfondo",
        "corrida",
        "cyclocross",
        "festival",
        "carnival",
        "carnaval",
        "karneval",
        "festivalul",
        "kirmes",
        "kermesse",
        "regatta",
    ]
)
# Written over the road where an event starts and ends. They say one was held, never which.
COURSE_WORDS = frozenset(
    [
        "start",
        "finish",
        "depart",
        "arrivee",
        "aankomst",
        "ziel",
        "llegada",
        "meta",
        "arrivo",
        "partenza",
        "traguardo",
    ]
)
HALF = frozenset({"half", "semi", "halve", "halb", "demi", "21"})
# Words a name may hold beside its event word and its town.
QUALIFIERS = frozenset(["night", "nuit", "nacht", "city", "international", "urban", "kids"]) | (
    HALF - {"21"}
)
ARTICLES = frozenset({"la", "le", "les", "the", "de", "het", "der", "die", "das"})
SMALL_WORDS = ARTICLES | frozenset(
    [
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
    ]
)
YEAR = re.compile(r"20[0-4]\d")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+")
# One town under the names its own signs use.
_SAME_TOWN = (
    frozenset({"bruxelles", "brussels", "brussel", "bxl"}),
    frozenset({"gent", "ghent", "gand"}),
    frozenset({"antwerp", "antwerpen", "anvers"}),
    frozenset({"cologne", "koln"}),
    frozenset({"munich", "munchen"}),
    frozenset({"vienna", "wien", "vienne"}),
    frozenset({"copenhagen", "kobenhavn", "copenhague", "kopenhagen"}),
    frozenset({"florence", "firenze", "florenz"}),
    frozenset({"geneva", "geneve", "genf"}),
    frozenset({"lisbon", "lisboa", "lisbonne", "lissabon"}),
    frozenset({"london", "londres"}),
    frozenset({"milan", "milano", "mailand"}),
    frozenset({"prague", "praha", "prag"}),
    frozenset({"turin", "torino"}),
    frozenset({"warsaw", "warszawa", "varsovie", "warschau"}),
)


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


def town_words(names: set[str]) -> frozenset[str]:
    """Every word a sign may use for these towns."""
    found = {w for name in names for w in words_of(name) if len(w) > 3 and w not in SMALL_WORDS}
    return frozenset(found.union(*(same for same in _SAME_TOWN if same & found)))


def is_town(word: str, towns: frozenset[str]) -> bool:
    """Whether a word on a sign is one of the towns, one letter in six misread at most."""
    if word in towns:
        return True
    return len(word) > 4 and any(
        len(town) > 4 and SequenceMatcher(None, word, town).ratio() >= 0.85 for town in towns
    )
