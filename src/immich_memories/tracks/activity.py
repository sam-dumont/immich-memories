"""How somebody moved, in a few broad ways: what the file calls it, and how fast it went.

A FIT file says its sport in the words of an official list, which its reader carries. GPX and TCX
files say it in anybody's words: those go to the sport of that list they resemble most. Only the
list's sports have a kind here, and only where the kind changes what a map says; every other one,
in the air, on the water or with an engine, is told in the general way, as is a file that says
nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from functools import cache

from immich_memories.tracks import rules
from immich_memories.tracks.rules import SportFamily

__all__ = ["kind_of_travel", "stated_kind"]

# Its names are those of the FIT list; a test checks that.
KINDS: dict[SportFamily, tuple[str, ...]] = {
    SportFamily.FOOT: (
        "walking",
        "hiking",
        "mountaineering",
        "snowshoeing",
        "wheelchair_push_walk",
        "golf",
        "hunting",
    ),
    SportFamily.RUN: ("running", "wheelchair_push_run"),
    SportFamily.RIDE: (
        "cycling",
        "e_biking",
        "inline_skating",
        "ice_skating",
        "cross_country_skiing",
        "horseback_riding",
    ),
    SportFamily.SKI: ("alpine_skiing", "snowboarding"),
}
# A shared beginning shorter than this is chance.
_ALIKE = 4


def kind_of_travel(words: Iterable[str], kmh: float) -> SportFamily:
    """The kind of the first of the file's words that says one, unless the speed rules it out;
    without any, a walk is known by its speed and everything else is general."""
    named = next(filter(None, map(stated_kind, words)), None)
    if named is None:
        return SportFamily.FOOT if kmh <= rules.WALKS_KMH else SportFamily.OTHER
    on_foot = named in {SportFamily.FOOT, SportFamily.RUN}
    most = rules.FOOT_MOST_KMH if on_foot else rules.MOST_KMH
    return SportFamily.OTHER if kmh > most else named


@cache
def stated_kind(word: str) -> SportFamily | None:
    """What a file's word for a sport means; None when it says nothing, or two things at once."""
    kinds = _kinds()
    if word in kinds:
        return kinds[word]
    # The last part says what it is, those before it which one: "mountain_biking".
    for part in reversed(word.split("_")):
        alike = {name: _alike(part, name) for name in kinds}
        best = max(alike.values(), default=0)
        found = {kinds[name] for name, much in alike.items() if best and much == best}
        if len(found) == 1:
            return found.pop()
        if found:
            return None
    return None


@cache
def _kinds() -> dict[str, SportFamily | None]:
    """The kind of every sport of the official list; None for those that aren't a way to move."""
    from fitdecode.profile import FIELD_TYPES

    placed = {name: kind for kind, names in KINDS.items() for name in names}
    return {
        name: placed.get(name, SportFamily.OTHER)
        for name in FIELD_TYPES["sport"].enum.values()
        if name not in _NO_WAY_TO_MOVE
    }


# The list's words for "something".
_NO_WAY_TO_MOVE = {"generic", "all", "training", "transition", "multisport"}


def _alike(part: str, name: str) -> int:
    """How many letters a word shares with a sport: the stem of one of its words inside it, or
    a common beginning."""
    return max((_shared(part, stem) for stem in _stems(name)), default=0)


def _shared(part: str, stem: str) -> int:
    if stem in part:
        return len(stem)
    same = next((n for n, (a, b) in enumerate(zip(part, stem, strict=False)) if a != b), None)
    same = min(len(part), len(stem)) if same is None else same
    return same if same >= _ALIKE else 0


def _stems(name: str) -> Iterator[str]:
    """The words of a sport that say what is done, without their ending."""
    for word in name.split("_"):
        if word.endswith("ing"):
            yield re.sub(r"([^aeiou])\1$", r"\1", word.removesuffix("ing"))
