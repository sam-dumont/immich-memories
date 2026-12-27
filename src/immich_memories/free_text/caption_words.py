"""What a caption names as a person, in English, and which specific company kind (#2061).

Captions are always written in English (the captioner never writes another language), so
these tables need no locale: a caption word is matched once, against a curated list, not
"any WordNet person sense" (real WordNet's first-sense hypernym chain still reaches a
person synset for ordinary nouns, such as "fields" or "village", that are not about people).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# ---------------------------------------------------------------------------------------
# Caption-side (English only): what counts as a person, and which specific kind.
# ---------------------------------------------------------------------------------------

# Curated, not "any WordNet person sense": real WordNet's first-sense hypernym chain
# still reaches a person synset for common nouns that are not about people at all. Only a
# word on this list names a person on a caption (#2061).
PERSON_WORDS = frozenset(
    {
        "person",
        "people",
        "human",
        "humans",
        "man",
        "men",
        "woman",
        "women",
        "child",
        "children",
        "kid",
        "kids",
        "boy",
        "boys",
        "girl",
        "girls",
        "baby",
        "babies",
        "toddler",
        "toddlers",
        "infant",
        "infants",
        "teenager",
        "teenagers",
        "teen",
        "teens",
        "adolescent",
        "adolescents",
        "adult",
        "adults",
        "family",
        "families",
        "couple",
        "couples",
        "friend",
        "friends",
        "parent",
        "parents",
        "folks",
        "crowd",
        "crowds",
        "audience",
        "audiences",
        "spectator",
        "spectators",
        "onlooker",
        "onlookers",
        "bystander",
        "bystanders",
        "visitor",
        "visitors",
        "tourist",
        "tourists",
        "guest",
        "guests",
        "hiker",
        "hikers",
        "skier",
        "skiers",
        "player",
        "players",
        "lady",
        "ladies",
        "pedestrian",
        "pedestrians",
        "cyclist",
        "cyclists",
        "rider",
        "riders",
        "performer",
        "performers",
        "musician",
        "musicians",
        "singer",
        "singers",
        "dancer",
        "dancers",
        "actor",
        "actors",
        "entertainer",
        "entertainers",
        "band",
        "bands",
        "drummer",
        "drummers",
        "guitarist",
        "guitarists",
        "pianist",
        "pianists",
        "violinist",
        "violinists",
        "rapper",
        "rappers",
        "choir",
        "choirs",
        "orchestra",
        "orchestras",
        "dj",
        "djs",
        # Family relations WordNet's person hypernym reached that the curated list missed
        # (#2061 round 3): a captioner writes "son" or "mother", not "child" or "adult".
        "son",
        "sons",
        "daughter",
        "daughters",
        "father",
        "fathers",
        "mother",
        "mothers",
        "newborn",
        "newborns",
        "grandchild",
        "grandchildren",
        "grandson",
        "grandsons",
        "granddaughter",
        "granddaughters",
        "grandpa",
        "grandma",
        "grandfather",
        "grandmother",
        "stranger",
        "strangers",
        "face",
        "faces",
        # What a captioner writes for people with no role or relation (#2327): read off
        # the banked captions' own nouns WordNet files under person, each one reviewed by
        # hand. Words that chain also reaches but that show nobody ("fields", "village",
        # "church", "mannequin") stay out, and a test keeps them out.
        "individual",
        "individuals",
        "someone",
        "somebody",
        "anyone",
        "everyone",
        "guy",
        "guys",
        "attendee",
        "attendees",
        "participant",
        "participants",
        "member",
        "members",
        "patron",
        "patrons",
        "shopper",
        "shoppers",
        "customer",
        "customers",
        "passenger",
        "passengers",
        "vendor",
        "vendors",
        "worker",
        "workers",
        "staff",
        "student",
        "students",
        "teacher",
        "teachers",
        "doctor",
        "doctors",
        "chef",
        "chefs",
        "photographer",
        "photographers",
        "caregiver",
        "caregivers",
        "presenter",
        "presenters",
        "soldier",
        "soldiers",
        "firefighter",
        "firefighters",
        "lifeguard",
        "lifeguards",
        "runner",
        "runners",
        "jogger",
        "joggers",
        "athlete",
        "athletes",
        "swimmer",
        "swimmers",
        "surfer",
        "surfers",
        "diver",
        "divers",
        "climber",
        "climbers",
        "snowboarder",
        "snowboarders",
        "skateboarder",
        "skateboarders",
        "gymnast",
        "gymnasts",
        "goalie",
        "jockey",
        "adventurer",
        "adventurers",
        # Relations and occasions the list lacked; the standing facts kept the last four
        # on a list of their own until the two were merged.
        "brother",
        "brothers",
        "sister",
        "sisters",
        "sibling",
        "siblings",
        "husband",
        "wife",
        "boyfriend",
        "girlfriend",
        "dad",
        "dads",
        "mom",
        "moms",
        "mum",
        "mums",
        "bride",
        "brides",
        "groom",
        "grooms",
        "newlywed",
        "newlyweds",
        "vocalist",
        "vocalists",
        "acrobat",
        "acrobats",
        # Performer evidence that is not a role noun: what the caption shows them doing,
        # or the props around them (Case 30: audience-framed shots with no performer noun).
        "singing",
        "performing",
        "microphone",
        "microphones",
    }
)

# A specific company kind within PERSON_WORDS: "children", "teens", "performers" or
# "audience". A word not here but still in PERSON_WORDS is generic "people".
CAPTION_KIND: dict[str, str] = {
    **dict.fromkeys(
        (
            "child",
            "children",
            "kid",
            "kids",
            "toddler",
            "toddlers",
            "infant",
            "infants",
            "baby",
            "babies",
            "newborn",
            "newborns",
            "grandchild",
            "grandchildren",
        ),
        "children",
    ),
    **dict.fromkeys(
        ("teenager", "teenagers", "teen", "teens", "adolescent", "adolescents"), "teens"
    ),
    **dict.fromkeys(
        (
            "performer",
            "performers",
            "musician",
            "musicians",
            "singer",
            "singers",
            "band",
            "bands",
            "dancer",
            "dancers",
            "actor",
            "actors",
            "entertainer",
            "entertainers",
            "drummer",
            "drummers",
            "guitarist",
            "guitarists",
            "pianist",
            "pianists",
            "violinist",
            "violinists",
            "rapper",
            "rappers",
            "choir",
            "choirs",
            "orchestra",
            "orchestras",
            "dj",
            "djs",
            "vocalist",
            "vocalists",
            "acrobat",
            "acrobats",
            "singing",
            "performing",
            "microphone",
            "microphones",
        ),
        "performers",
    ),
    **dict.fromkeys(
        (
            "crowd",
            "crowds",
            "audience",
            "audiences",
            "spectator",
            "spectators",
            "onlooker",
            "onlookers",
            "bystander",
            "bystanders",
        ),
        "audience",
    ),
}


def caption_kind_of(word: str) -> str | None:
    """The specific company kind a caption word names ("children", "teens", "performers",
    "audience"), or "people" for any other word in `PERSON_WORDS`, or None for neither."""
    folded = word.lower()
    if folded in CAPTION_KIND:
        return CAPTION_KIND[folded]
    return "people" if folded in PERSON_WORDS else None


# What a caption calls a child besides the children's own words. Read only to leave children
# out: "a girl singing on stage" still belongs in "only the performers".
_CHILD_TOO = frozenset(
    {
        "boy",
        "boys",
        "girl",
        "girls",
        "preschooler",
        "preschoolers",
        "schoolchild",
        "schoolchildren",
        "youngster",
        "youngsters",
    }
)


def shows_kind(word: str, kind: str) -> bool:
    """Whether a caption's word shows the company kind a request leaves out."""
    if kind == "children" and word.lower() in _CHILD_TOO:
        return True
    found = caption_kind_of(word)
    return found is not None and kind in ("people", found)


# Every company kind this package names, for a caller that needs to tell a kind word
# ("people", "performers") apart from an ordinary excluded phrase ("toy cars") (#2061).
KINDS = frozenset({"people", "children", "teens", "performers", "audience"})

_WORD = re.compile(r"\w+")


def _numbers(word: str) -> set[str]:
    # A word in either number ("cars", "ferries"), so "no cars" leaves out "a car".
    if len(word) < 4 or not word.endswith("s"):
        return {word}
    forms = {word, word[:-1]}
    if word.endswith("es"):
        forms.add(word[:-2])
    if word.endswith("ies"):
        forms.add(word[:-3] + "y")
    return forms


def shows_any(phrases: Iterable[str], caption: str) -> bool:
    """Whether the caption shows one of the phrases a request left out.

    A company kind ("people", "audience") goes by the curated person words, any other phrase by
    its own words, all of them in the caption, in either number. The pool's filter and the
    check on the finished cut both ask here.
    """
    words = _WORD.findall(caption.lower())
    held = set().union(*map(_numbers, words))
    for phrase in phrases:
        kind = phrase.strip().lower()
        if kind in KINDS and any(shows_kind(word, kind) for word in words):
            return True
        said = _WORD.findall(kind)
        if said and all(_numbers(word) & held for word in said):
            return True
    return False
