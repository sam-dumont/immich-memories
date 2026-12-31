"""Remake the passes, mountains, resorts, climbs, cobbled sectors and circuits that a map can name.

    uv run python scripts/build_named_ways.py

What Wikidata (CC0 1.0) files under the classes below and has a point for, with its names in the
languages a film can have. It asks for classes and for what is in them, so the answer is the same
for everybody. The app reads the file it writes and never asks Wikidata itself.
"""

from __future__ import annotations

import http.client
import json
import lzma
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Iterable
from itertools import chain, product
from pathlib import Path

from immich_memories.i18n import SUPPORTED_LOCALES

HOST = "https://query.wikidata.org/sparql"
OUT = Path(__file__).parents[1] / "src/immich_memories/route_map/bundled_places/named_ways.tsv.xz"
# Always told of: mountain pass, cycling climb, steep road, pavé sector.
PASS, CLIMB, STEEP, COBBLES = "Q133056", "Q5762701", "Q5409910", "Q3477426"
# There are far too many of these, and few are climbs: hill, slope, street, mountain. Those that
# Wikidata says are for cycling, or a kind of it, are the ones people know by their name.
WITH_SPORT, CYCLING = ("Q54050", "Q944588", "Q79007", "Q8502"), "Q2215841"
KINDS = {COBBLES: "cobbles", CLIMB: "climb", STEEP: "climb"} | dict.fromkeys(WITH_SPORT, "climb")
# A saddle is a pass without a road's name for it. A climb can end in a ski resort as well.
SADDLE, RESORT = "Q10862618", "Q130003"
KINDS |= {PASS: "pass", SADDLE: "pass", RESORT: "resort"}
# A circuit is told by the length of its lap, as a pass is by its height.
CIRCUIT = "Q2338524"
STATE = "Q3624078"
# "Cycling in ...": an article, whose title is no name of a place.
ARTICLE = "Q29791211"


# A mountain, volcano or summit, when more than a few know it: written about in this many languages,
# or the start or the end of a race or a road. Whether somebody went up is for the app to see.
MOUNTAINS, KNOWN_IN = ("Q8502", "Q8072", "Q207326"), 5
ENDS_AT = "wdt:P1444|wdt:P1427|wdt:P609"
# From an article to its subject.
_ABOUT = "wdt:P921|wdt:P1269"
_AT_ONCE = 400
# Metres between two heights of one place.
_AGREE_M = 30.0


def _any_of(classes: Iterable[str]) -> str:
    return (
        f"VALUES ?c {{ {' '.join(f'wd:{each}' for each in classes)} }} ?i wdt:P31 ?c; wdt:P625 ?p."
    )


ALL = (
    _any_of((PASS, SADDLE, RESORT, CLIMB, STEEP, COBBLES)),
    f"?s wdt:P279* wd:{CYCLING}. ?i wdt:P641 ?s. {_any_of(WITH_SPORT)}",
)


def asked(query: str) -> list[dict[str, tuple[str, str]]]:
    body = urllib.parse.urlencode({"query": query}).encode()
    headers = {"Accept": "application/sparql-results+json", "User-Agent": "open-data-build/1.0"}
    for rest in (10, 30, 60, None):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(HOST, body, headers), timeout=180
            ) as said:
                rows = json.load(said)["results"]["bindings"]
            break
        except (OSError, ValueError, http.client.IncompleteRead):
            if rest is None:
                raise
            time.sleep(rest)
    return [
        {
            key: (each["value"].rsplit("/entity/", 1)[-1], each.get("xml:lang", ""))
            for key, each in row.items()
        }
        for row in rows
    ]


def tidy(label: str) -> str:
    """Without what tells two of the same name apart, as in "Col Vert (pass)"."""
    return re.sub(r"\s*\([^)]*\)$", "", " ".join(label.split()))


def without_class(label: str, classes: set[str]) -> str:
    """A sector or a resort is told as one already: only what comes after the name of the class, from
    its first capital."""
    matches = (each for each in classes if label.lower().startswith(each.lower() + " "))
    called = max(matches, key=len, default="")
    rest = label[len(called) :]
    start = next((at for at, letter in enumerate(rest) if letter.isupper()), None)
    return rest[start:] if called and start is not None else label


def is_latin(label: str) -> bool:
    return all("LATIN" in unicodedata.name(each, "") for each in label if each.isalpha())


def each_of(items: Iterable[str]) -> list[str]:
    """The items as a query takes them, as many as one answer has room for."""
    every = sorted(set(items))
    return [
        f"VALUES ?i {{ {' '.join(f'wd:{item}' for item in every[at : at + _AT_ONCE])} }}"
        for at in range(0, len(every), _AT_ONCE)
    ]


def spoken_at(items: Iterable[str]) -> dict[str, set[str]]:
    """The codes of the official languages where each is."""
    codes: dict[str, set[str]] = defaultdict(set)
    states = f"?s wdt:P31 wd:{STATE}; wdt:P37/wdt:P424 ?code."
    for row in asked(f"SELECT DISTINCT ?s ?code WHERE {{ {states} }}"):
        codes[row["s"][0]].add(row["code"][0])
    found: dict[str, set[str]] = defaultdict(set)
    for some in each_of(items):
        for row in asked(f"SELECT ?i ?s WHERE {{ {some} ?i wdt:P17 ?s }}"):
            found[row["i"][0]] |= codes[row["s"][0]]
    return found


def names_of(items: Iterable[str], languages: Iterable[str]) -> dict[str, dict[str, str]]:
    """The names of each, by their language."""
    found: dict[str, dict[str, str]] = defaultdict(dict)
    said = ",".join(f"'{code}'" for code in sorted(languages))
    for some in each_of(items):
        named = f"?i rdfs:label ?l. FILTER(LANG(?l) IN ({said}))"
        for row in asked(f"SELECT ?i ?l WHERE {{ {some} {named} }}"):
            (item, _), (label, lang) = row["i"], row["l"]
            found[item][lang] = tidy(label)
    return found


def mountains() -> set[str]:
    found = set()
    known = f"?i wikibase:sitelinks ?n. FILTER(?n >= {KNOWN_IN})"
    for kind, why in product(MOUNTAINS, (known, f"[] {ENDS_AT} ?i.")):
        of_it = f"?i wdt:P31/wdt:P279* wd:{kind}; wdt:P625 []; wdt:P2044 []. {why}"
        found |= {row["i"][0] for row in asked(f"SELECT DISTINCT ?i WHERE {{ {of_it} }}")}
    return found


def lengths(kind: str) -> dict[str, set[float]]:
    """A lap or a cobbled sector, in metres."""
    found: dict[str, set[float]] = defaultdict(set)
    lap = "p:P2043/psn:P2043/wikibase:quantityAmount ?l"
    for row in asked(f"SELECT ?i ?l WHERE {{ ?i wdt:P31 wd:{kind}; wdt:P625 []; {lap} }}"):
        found[row["i"][0]].add(float(row["l"][0]))
    return found


def one_height(heights: set[float]) -> float | None:
    """None when they don't agree: nobody knows which is right."""
    agree = heights and max(heights) - min(heights) <= _AGREE_M
    return sum(heights) / len(heights) if agree else None


def called_there(own: dict[str, str], english: str) -> str:
    """The name in the place's own language; of several, the one most of them or English share.
    Without any, or in letters a film may not have, the English one."""
    latin = [label for _, label in sorted(own.items()) if is_latin(label)]
    if not latin:
        return english if is_latin(english) else ""
    return max(latin, key=lambda label: (latin.count(label), label == english))


def main() -> None:
    languages = sorted({code.lower() for code in SUPPORTED_LOCALES} | {"mul", "pt", "zh"})
    told = f"VALUES ?c {{ wd:{COBBLES} wd:{RESORT} }} ?c rdfs:label|skos:altLabel ?l"
    classes: dict[str, set[str]] = defaultdict(set)
    for row in asked(f"SELECT ?l WHERE {{ {told} }}"):
        label, language = row["l"]
        classes[language].add(label)
    kinds: dict[str, set[str]] = defaultdict(set)
    points: dict[str, set[tuple[str, str]]] = defaultdict(set)
    heights: dict[str, set[float]] = defaultdict(set)
    items = {row["i"][0] for each in ALL for row in asked(f"SELECT DISTINCT ?i WHERE {{ {each} }}")}
    peaks = mountains() - items
    laps = lengths(CIRCUIT)
    sectors = lengths(COBBLES)
    coverage: dict[str, int] = {}
    height = "OPTIONAL { ?i p:P2044/psn:P2044/wikibase:quantityAmount ?h }"
    for some in each_of({*items, *peaks, *laps}):
        for row in asked(
            f"SELECT ?i ?c ?p ?h ?n WHERE {{ {some} ?i wdt:P31 ?c; wdt:P625 ?p. "
            f"{height} OPTIONAL {{ ?i wikibase:sitelinks ?n }} }}"
        ):
            item = row["i"][0]
            if "n" in row:
                coverage[item] = int(row["n"][0])
            kinds[item].add(row["c"][0])
            if point := re.fullmatch(r"Point\((\S+) (\S+)\)", row["p"][0]):
                points[item].add((point[2], point[1]))
            if "h" in row:
                heights[item].add(float(row["h"][0]))
    # An article on riding somewhere has the title of an article: the place it is about has the name.
    subjects = {
        row["i"][0]: row["m"][0]
        for some in each_of(items)
        for row in asked(f"SELECT ?i ?m WHERE {{ {some} ?i {_ABOUT} ?m }} ORDER BY ?m")
    }
    called = {
        item: subjects.get(item, item)
        for item in {*items, *peaks, *laps}
        if item in subjects or ARTICLE not in kinds[item]
    }
    # What it is called where it is, in the official languages of its country.
    spoken = spoken_at(called.values())
    labels = names_of(called.values(), {*languages, *chain.from_iterable(spoken.values())})
    lines = []
    for item, named in called.items():
        every = labels[named]
        names = {lang: label for lang, label in every.items() if lang in languages}
        known = sorted({KINDS[each] for each in kinds[item] if each in KINDS})
        if item in peaks:
            known = ["mountain"]
        if item in laps:
            known, heights[item] = ["circuit"], laps[item]
        high = one_height(heights[item])
        # Of two points nobody knows which is right. At a top the heights of the way say it.
        by_height = known in (["pass"], ["mountain"]) and high is not None
        if not known or not (len(points[item]) == 1 or by_height):
            continue
        if known in (["mountain"], ["circuit"]) and high is None:
            continue
        own_names = {code: every[code] for code in spoken[named] if code in every}
        if {"cobbles", "resort"} & {*known}:
            # A translation can repeat the local class word along with the name.
            local_classes = {word for code in spoken[named] for word in classes[code]}
            names = {
                lang: without_class(label, classes[lang] | local_classes)
                for lang, label in names.items()
            }
            own_names = {k: without_class(label, local_classes) for k, label in own_names.items()}
        local = called_there(own_names, names.get("en", ""))
        own = [
            f"{lang}={label}"
            for lang, label in sorted(names.items())
            if label.lower() != local.lower() and lang != "mul"
        ]
        if not local and not own:
            continue
        if links := coverage.get(item):
            own.append(f"links={links}")
        if len(sectors.get(item, ())) == 1:
            own.append(f"metres={next(iter(sectors[item])):.0f}")
        tall = "" if high is None else f"{high:.0f}"
        lines += [
            "\t".join([",".join(known), f"{float(y):.4f}", f"{float(x):.4f}", tall, local, *own])
            for y, x in points[item]
        ]
    lines = sorted(set(lines))
    text = "\n".join(lines) + "\n"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(lzma.compress(text.encode(), preset=9))
    print(f"{len(lines)} places, {OUT.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
