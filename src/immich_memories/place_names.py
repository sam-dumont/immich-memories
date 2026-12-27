"""Short, common names for islands and regions, offline.

Immich names a picture's region with GeoNames' admin-1 label, and an opt-in
geocoder may answer with an administrative unit ("Regional Unit of Heraklion",
"Région Crète"). A title wants the name people say: "Crete", "Crète". This
module holds the small tables that get there without asking anyone:

- `short_place_name` drops administrative wording and maps local spellings to
  the English name the rest of the app reads ("Puglia" -> "Apulia").
- `island_at` finds the island a picture was taken on, for the islands GeoNames
  files under a larger region (Mallorca under the Balearic Islands). Islands
  that are their own region (Crete, Sicily, Sardinia, Corsica) or their own
  country (Cyprus) need no box, but the ones listed here win over their region.
- `localise_place_part` gives an English island or region name in the film's
  language, and leaves any name it does not know as it is.
- `one_script_name` keeps one script of a name OpenStreetMap writes in several
  ("Medina ⵎⴷⵉⵏⴰ المدينة" -> "Medina" in a Latin-script film).

The bounding boxes are hand-drawn from public coordinates, tight enough that
the nearest mainland stays outside, and each is also checked against the
picture's country.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class _Island:
    name: str
    country: str
    south: float
    west: float
    north: float
    east: float

    def holds(self, lat: float, lon: float, country: str) -> bool:
        return (
            country == self.country
            and self.south <= lat <= self.north
            and self.west <= lon <= self.east
        )


_ISLANDS = (
    _Island("Crete", "Greece", 34.80, 23.45, 35.72, 26.40),
    _Island("Rhodes", "Greece", 35.85, 27.68, 36.48, 28.25),
    _Island("Corfu", "Greece", 39.35, 19.60, 39.83, 20.12),
    _Island("Santorini", "Greece", 36.33, 25.33, 36.48, 25.49),
    _Island("Mykonos", "Greece", 37.39, 25.29, 37.51, 25.47),
    _Island("Zakynthos", "Greece", 37.64, 20.62, 37.95, 20.99),
    _Island("Kos", "Greece", 36.72, 26.90, 36.91, 27.36),
    _Island("Cyprus", "Cyprus", 34.55, 32.25, 35.72, 34.62),
    _Island("Mallorca", "Spain", 39.25, 2.30, 39.97, 3.48),
    _Island("Menorca", "Spain", 39.79, 3.78, 40.10, 4.33),
    _Island("Ibiza", "Spain", 38.82, 1.15, 39.12, 1.63),
    _Island("Tenerife", "Spain", 27.99, -16.93, 28.60, -16.10),
    _Island("Gran Canaria", "Spain", 27.73, -15.84, 28.19, -15.35),
    _Island("Lanzarote", "Spain", 28.83, -13.89, 29.25, -13.41),
    _Island("Fuerteventura", "Spain", 28.04, -14.52, 28.76, -13.82),
    _Island("Madeira", "Portugal", 32.62, -17.27, 32.88, -16.65),
    _Island("Oléron", "France", 45.78, -1.42, 46.05, -1.18),
    _Island("Bali", "Indonesia", -8.85, 114.43, -8.06, 115.71),
    _Island("Oahu", "United States", 21.25, -158.29, 21.72, -157.64),
    _Island("Maui", "United States", 20.57, -156.70, 21.04, -155.97),
    _Island("Kauai", "United States", 21.86, -159.80, 22.24, -159.29),
    _Island("Big Island", "United States", 18.90, -156.07, 20.28, -154.79),
)

# Local or administrative spellings -> the English name the app reads.
_ENGLISH = {
    "puglia": "Apulia",
    "sachsen": "Saxony",
    "freistaat sachsen": "Saxony",
    "niedersachsen": "Lower Saxony",
    "bayern": "Bavaria",
    "kriti": "Crete",
    "κρήτη": "Crete",
    "κρήτης": "Crete",  # genitive, from a standalone "island"/"state" value
    "crète": "Crete",
    "sicilia": "Sicily",
    "sardegna": "Sardinia",
    "corse": "Corsica",
    "toscana": "Tuscany",
    "lombardia": "Lombardy",
    "piemonte": "Piedmont",
    "cataluña": "Catalonia",
    "catalunya": "Catalonia",
    "andalucía": "Andalusia",
    "illes balears": "Balearic Islands",
    "islas baleares": "Balearic Islands",
    "canarias": "Canary Islands",
    "bretagne": "Brittany",
    "normandie": "Normandy",
    "notio aigaio": "South Aegean",
    "ionia nisia": "Ionian Islands",
    "attiki": "Attica",
    "majorque": "Mallorca",
}

# English island and region names in French. Anything absent stays English,
# which for most US states and many regions is also the French name.
_FRENCH = {
    "Crete": "Crète",
    "Rhodes": "Rhodes",
    "Corfu": "Corfou",
    "Santorini": "Santorin",
    "Zakynthos": "Zante",
    "Cyprus": "Chypre",
    "Mallorca": "Majorque",
    "Menorca": "Minorque",
    "Gran Canaria": "Grande Canarie",
    "Madeira": "Madère",
    "Big Island": "Grande Île d'Hawaï",
    "Apulia": "Pouilles",
    "Saxony": "Saxe",
    "Lower Saxony": "Basse-Saxe",
    "Bavaria": "Bavière",
    "Sicily": "Sicile",
    "Sardinia": "Sardaigne",
    "Corsica": "Corse",
    "Tuscany": "Toscane",
    "Lombardy": "Lombardie",
    "Piedmont": "Piémont",
    "Campania": "Campanie",
    "Calabria": "Calabre",
    "Liguria": "Ligurie",
    "Catalonia": "Catalogne",
    "Andalusia": "Andalousie",
    "Balearic Islands": "Îles Baléares",
    "Canary Islands": "Îles Canaries",
    "Brittany": "Bretagne",
    "Normandy": "Normandie",
    "South Aegean": "Égée-Méridionale",
    "Ionian Islands": "Îles Ioniennes",
    "Attica": "Attique",
    "California": "Californie",
    "Florida": "Floride",
    "Hawaii": "Hawaï",
    "Scotland": "Écosse",
    "England": "Angleterre",
    "Wales": "pays de Galles",
    "Flanders": "Flandre",
    "Wallonia": "Wallonie",
}

_ADMIN_PREFIXES = (
    "decentralized administration of ",
    "regional unit of ",
    "region of ",
    "autonomous province of ",
    "province of ",
    "free state of ",
    "state of ",
    "municipality of ",
    "municipal unit of ",
    "municipal district of ",
    "région ",
    # French, from a real Nominatim answer for Marrakesh (#2637): "Arrondissement de Gueliz".
    "arrondissement de ",
    "provincia di ",
    "provincia de ",
    # German, from a real Nominatim answer for a Greek municipality with no French or
    # German translation (#1954): OSM's own German fields carry the admin word, and the
    # place name that follows stays nominative (German does not decline it).
    "regionalbezirk ",
    "provinz ",
    "region ",
)
# These admin words only ever precede an inflected (genitive) form of the place name:
# dropping the word leaves a declined fragment a native reader would flag as wrong
# ("Δήμος Πλατανιά" -> "Πλατανιά", genitive of "Πλατανιάς"; "Περιφέρεια Κρήτης" ->
# "Κρήτης", genitive of "Κρήτη"). Unlike `_ADMIN_PREFIXES`, these are never stripped
# to a bare name -- the whole label is treated as naming nothing at that scale, the
# same as a missing key, so a caller falls back to a nominative name it already has
# (a village, or the trip's own picture-derived country/island). From real Nominatim
# answers for the same Greek point (#1954) and its Russian translation.
_INFLECTED_ADMIN_PREFIXES = (
    "δήμοσ ",  # Greek: Δήμος, municipality (ς folds to σ)
    "περιφερειακή ενότητα ",  # Greek: regional unit
    "περιφέρεια ",  # Greek: region
    "периферийная единица ",  # Russian: regional unit
    "периферия ",  # Russian: region
)
# Latvian (novads, pagasts), Lithuanian (savivaldybė, seniūnija) and Finnish (kunta,
# kaupunki) admin words sit in the same table in Nominatim's data, but unlike Estonian's,
# the name in front of them is genitive, not nominative: "Helsingin kaupunki" ->
# "Helsingin" is "of Helsinki", not "Helsinki" (#1971 rejected the same genitive-fragment
# outcome for Greek). Treated the same way as `_INFLECTED_ADMIN_PREFIXES`: the whole label
# names nothing at this scale, so a caller falls back to a nominative name it already has
# -- Immich's own `exif.city`, which GeoNames always gives in the nominative with no admin
# word ("Helsinki", "Saue"), never a hand-written genitive-to-nominative table (#2074).
_INFLECTED_ADMIN_SUFFIXES = (
    " novads",
    " pagasts",
    " savivaldybė",
    " seniūnija",
    " kunta",
    " kaupunki",
)
_ADMIN_SUFFIXES = (
    " regional unit",
    " municipal unit",
    " municipality",
    " region",
    " province",
    " district",
    " governorate",
    " (quarter)",
    " (district)",
    # Estonian administrative units (#2066), found in the #1719 campaign. Each is a
    # separate word after the place name, so the leading space keeps a name that only
    # ends in the same letters -- "Tallinn", "Narva-Jõesuu" -- untouched: there is no
    # space before "linn" or "linna" inside those names to match against.
    " vald",
    " linn",
    " alevik",
    " alev",
    " küla",
    " maakond",
    " valla",  # genitive of "vald", as Nominatim sometimes answers
    " linna",  # genitive of "linn", as Nominatim sometimes answers
)

# OpenStreetMap's `city` for all of London is the region around it. By name, not by dropping
# "Greater": Greater Noida is a city of its own.
_REGION_FOR_A_CITY = {
    "greater london": "London",
    "grand londres": "Londres",
    "groot-londen": "Londen",
    "gran londres": "Londres",
    "grande londres": "Londres",
    "grande londra": "Londra",
    "wielki londyn": "Londyn",
    "velký londýn": "Londýn",
    "storlondon": "London",
    "большой лондон": "Лондон",
}

# How "A and B" is joined in each title language.
_AND = {
    "en": " and ",
    "fr": " et ",
    "nl": " en ",
    "de": " und ",
    "es": " y ",
    "it": " e ",
    "pt-BR": " e ",
    "pt-PT": " e ",
    "pl": " i ",
    "cs": " a ",
    "sv": " och ",
    "ru": " и ",
    "ja": "・",
    "zh-Hans": "和",
    "ko": " 및 ",
}


# The script a film language is written in, by base language. Anything absent is Latin.
_LANGUAGE_SCRIPTS = {
    "el": frozenset({"GREEK"}),
    "ru": frozenset({"CYRILLIC"}),
    "uk": frozenset({"CYRILLIC"}),
    "bg": frozenset({"CYRILLIC"}),
    "sr": frozenset({"CYRILLIC"}),
    "ar": frozenset({"ARABIC"}),
    "fa": frozenset({"ARABIC"}),
    "he": frozenset({"HEBREW"}),
    "ja": frozenset({"CJK"}),
    "zh": frozenset({"CJK"}),
    "ko": frozenset({"HANGUL"}),
    "th": frozenset({"THAI"}),
}
# Kana and Han letters write one Japanese word together; they are one script here.
_SCRIPT_FAMILIES = {"HIRAGANA": "CJK", "KATAKANA": "CJK", "KATAKANA-HIRAGANA": "CJK"}
# What joins two scripts in an OSM `name` ("Tanger - طنجة", "Agadir (أكادير)").
_RUN_EDGES = " \t-\u2013\u2014/,;:|\u00b7()[]"


def _script_of_letter(letter: str) -> str:
    family = unicodedata.name(letter, "").split(" ", 1)[0]
    return _SCRIPT_FAMILIES.get(family, family)


def _script_of_word(word: str) -> str | None:
    scripts = Counter(_script_of_letter(ch) for ch in word if ch.isalpha())
    return scripts.most_common(1)[0][0] if scripts else None


def _script_runs(name: str) -> list[tuple[str, str]]:
    """The name cut into runs of consecutive words in one script, in reading order."""
    runs: list[tuple[str | None, list[str]]] = []
    for word in name.split():
        script = _script_of_word(word)
        if runs and (script is None or runs[-1][0] in (None, script)):
            # A word with no letters ("-", "2") belongs to the run it sits in.
            runs[-1] = (runs[-1][0] or script, [*runs[-1][1], word])
        else:
            runs.append((script, [word]))
    return [
        (script, text)
        for script, words in runs
        if script is not None and (text := " ".join(words).strip(_RUN_EDGES))
    ]


def one_script_name(name: str, language: str) -> str | None:
    """A place name in one script: the film language's own if the name holds it (#2637).

    OpenStreetMap's plain `name` tag, which Nominatim answers with when a place has no
    name in the asked language, is often written in every local script at once
    ("Ouahat Sidi Brahim واحة سيدي ابراهيم"; "Medina ⵎⴷⵉⵏⴰ المدينة"). A caption shows one
    name. The run of words in the film language's script wins ("Medina" in Spanish,
    "المدينة" in Arabic); with no such run the native name stays native, never
    translated, but only its first script. A name written in one script is returned
    untouched; None when nothing in it is a word.
    """
    runs = _script_runs(name)
    if not runs:
        return None
    if len({script for script, _ in runs}) == 1:
        return name.strip()
    wanted = _film_scripts(language)
    return next((text for script, text in runs if script in wanted), runs[0][1])


def in_film_script(name: str, language: str) -> bool:
    """Whether every word of a place name is written in the film language's script."""
    wanted = _film_scripts(language)
    return all(script in wanted for script, _ in _script_runs(name))


def _film_scripts(language: str) -> frozenset[str]:
    return _LANGUAGE_SCRIPTS.get(language.split("-")[0].casefold(), frozenset({"LATIN"}))


def _is_latin(text: str) -> bool:
    return all(not ch.isalpha() or unicodedata.name(ch, "").startswith("LATIN") for ch in text)


def _first_alternate(label: str) -> str:
    """Nominatim sometimes answers with alternates ("A/B", "A; B"); a film label is one name."""
    return re.split(r"\s*[/;]\s*", label, maxsplit=1)[0]


def _stripped(label: str) -> str | None:
    """Administrative wording dropped, a known local spelling mapped to English.

    "Municipality of Platanias" -> "Platanias" (the boilerplate word is dropped; the
    town's own script and spelling are not touched). None when the label is an admin
    word followed by an inflected place name that cannot be safely un-inflected
    ("Δήμος Πλατανιά", "Helsingin kaupunki"): that is not a name, it names nothing at
    this scale.
    """
    name = _first_alternate(label.strip())
    folded = name.casefold()
    if folded in _REGION_FOR_A_CITY:
        return _REGION_FOR_A_CITY[folded]
    if any(folded.startswith(prefix) for prefix in _INFLECTED_ADMIN_PREFIXES):
        return None
    if any(folded.endswith(suffix) for suffix in _INFLECTED_ADMIN_SUFFIXES):
        return None
    for prefix in _ADMIN_PREFIXES:
        if folded.startswith(prefix):
            name, folded = name[len(prefix) :], folded[len(prefix) :]
    for suffix in _ADMIN_SUFFIXES:
        if folded.endswith(suffix):
            name, folded = name[: -len(suffix)], folded[: -len(suffix)]
    return _ENGLISH.get(folded, name)


def short_place_name(label: str | None) -> str | None:
    """The common English name for a region or city label, or None if it has none.

    Administrative wording is dropped ("Limassol District" -> "Limassol"), a
    known local spelling becomes English ("Puglia" -> "Apulia"), and a label
    left in a non-Latin script with no English name is None, so the trip is
    named one scale up rather than in an alphabet the title may not speak.
    """
    if not label:
        return None
    name = _stripped(label)
    return name if name and _is_latin(name) else None


def locality_name(label: str | None) -> str | None:
    """A town, village or district a viewer reads, administrative wording dropped.

    Unlike `short_place_name`, a locality with no English equivalent is kept in its
    own script rather than discarded (#1954): a Greek village is still a village when
    its film has no French name for it, never English boilerplate or a dropped label.
    """
    if not label:
        return None
    return _stripped(label)


def degraded_locality_name(label: str | None) -> str | None:
    """The last resort when nothing nominative names this place at all (#1954 follow-up).

    The owner's ruling: the native name in its correct (nominative) form when the data
    has it -- that is `locality_name` -- otherwise the admin word dropped from an
    inflected construction anyway, even though what remains is declined ("Δήμος
    Πλατανιά" -> "Πλατανιά", "Helsingin kaupunki" -> "Helsingin"). A slightly-off name
    beats no name; callers try this only after `locality_name` and a better-known name
    (Immich's own, a cluster's own members) have both failed.
    """
    if not label:
        return None
    name = _first_alternate(label.strip())
    folded = name.casefold()
    for prefix in _INFLECTED_ADMIN_PREFIXES:
        if folded.startswith(prefix):
            return name[len(prefix) :]
    for suffix in _INFLECTED_ADMIN_SUFFIXES:
        if folded.endswith(suffix):
            return name[: -len(suffix)]
    return locality_name(label)


def island_at(lat: float, lon: float, country: str) -> str | None:
    """The listed island this point is on, or None."""
    return next((i.name for i in _ISLANDS if i.holds(lat, lon, country)), None)


def localise_place_part(name: str, locale: str) -> str:
    """An English island or region name (or "A and B") in the film's language."""
    from immich_memories.place_name_translations import TRANSLATIONS

    names = _FRENCH if locale == "fr" else TRANSLATIONS.get(locale, {})
    parts = [names.get(part, part) for part in name.split(_AND["en"])]
    return _AND.get(locale, _AND["en"]).join(parts)


def is_known_area(english_name: str) -> bool:
    """Whether this is an island or region the tables above name."""
    return english_name in _FRENCH or any(i.name == english_name for i in _ISLANDS)


def area_name_groups() -> dict[str, frozenset[str]]:
    """Each island and region the tables above hold, by English name: all its names."""
    from immich_memories.place_name_translations import TRANSLATIONS

    groups = {name: {name} for name in [i.name for i in _ISLANDS] + list(_FRENCH)}
    for english, french in _FRENCH.items():
        groups[english].add(french)
    for table in TRANSLATIONS.values():
        for english, local in table.items():
            groups.setdefault(english, {english}).add(local)
    return {english: frozenset(names) for english, names in groups.items()}
