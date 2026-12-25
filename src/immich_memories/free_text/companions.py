"""What a request asks to see beside its subject's head noun: the night of "the city at night".

The head noun leads: it decides what a caption must be about. Every other word a photo can show
narrows it, so a picture belongs when its caption shows the head and each of them. Words that
place, date, count or ask are proven elsewhere, or by nothing, and are never looked for here.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from immich_memories.free_text.facts import PICTURE_WORDS
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.linking import FIRST_PERSON, GLUE, PREPOSITIONS, Reason
from immich_memories.free_text.reading import words_of

# WordNet's files for what a photo shows. A noun of any other file ("the colour of the leaves")
# counts only when captions say it of the subject.
_SEEN = frozenset(
    {
        "noun.act",
        "noun.animal",
        "noun.artifact",
        "noun.body",
        "noun.event",
        "noun.food",
        "noun.group",
        "noun.location",
        "noun.object",
        "noun.phenomenon",
        "noun.plant",
        "noun.substance",
    }
)
# Files whose kinds and parts are other names a caption gives the thing or the place ("a pane"
# of a window); an act's are other acts ("a market": shipping).
_NAMED_BY_KINDS = _SEEN - {"noun.act", "noun.event", "noun.body"}
# Where the camera stood, not what it saw: "the skyline from the bridge".
_VANTAGE = "from"
# Where people live is proven by the homes, not by a caption: indoors, none says "house".
HOMES = frozenset({"home", "house", "flat", "apartment", "place"})
_AT_A_PLACE = frozenset({"at", "in", "near", "around", "by"})
# A word that narrows a noun ("birthday cake", "black cat") filters only when enough captions
# say the two together: "black cat" is written hundreds of times, "live concert" hardly ever.
SAID_TOGETHER = 3
_CAPTIONS_PER_USE = 8000
UNSAID = "your captions do not say it of the subject, or it is where the camera stood"


class CaptionWords:
    """How many of the library's captions use each word."""

    def __init__(self, captions: Iterable[str | None]) -> None:
        said = [caption.lower() for caption in captions if caption]
        self._counts = Counter(word for caption in said for word in set(words_of(caption)))
        # Scaled to the library: 2 captions of a few thousand, 10 of eighty thousand.
        self._floor = max(2, len(said) // _CAPTIONS_PER_USE)
        self._said = said

    def knows(self, word: str) -> bool:
        """Whether any caption writes the word, in either number; vacuous with none read."""
        return not self._said or any(self._counts[form] for form in (word, f"{word}s", f"{word}es"))

    def writes(self, word: str) -> bool:
        """Whether any caption writes the word, in either number; false with none read."""
        return any(self._counts[form] for form in (word, f"{word}s", f"{word}es"))

    def says(self, quality: str, noun: str) -> bool:
        """Whether enough captions put the quality beside the noun, in either order."""
        # "closed eyes" is written "eyes closed"; the noun in either number.
        said = re.escape(quality.lower())
        thing = rf"{re.escape(noun.lower())}(?:e?s)?"
        form = re.compile(rf"\b(?:{said} {thing}|{thing} {said})\b")
        return self._enough(form.search(caption) is not None for caption in self._said)

    def says_both(self, one: Shown, other: Shown, lexicon: Lexicon) -> bool:
        """Whether enough captions show both, anywhere in the caption."""
        return self._enough(
            one.in_caption(caption, lexicon) and other.in_caption(caption, lexicon)
            for caption in self._said
        )

    @staticmethod
    def _enough(found: Iterable[bool]) -> bool:
        seen = 0
        for one in found:
            seen += one
            if seen >= SAID_TOGETHER:
                return True
        return False

    def uses(self, word: str) -> bool:
        """Whether the captions use the word often enough to be offered."""
        return sum(self._counts[form] for form in (word, f"{word}s", f"{word}es")) >= self._floor


@dataclass(frozen=True)
class Shown:
    """One thing a picture's caption must also show, and the words that say it."""

    word: str
    forms: frozenset[str]
    # The head nouns it goes with ("cats on a sofa and dogs"); empty is the whole subject.
    of: tuple[str, ...] = ()

    def in_caption(self, caption: str, lexicon: Lexicon) -> bool:
        """Whether the caption says it, in either number, as a noun, an adjective or a verb."""
        return any(
            word in self.forms
            or lexicon.noun_base(word) in self.forms
            or (word not in GLUE and lexicon.verb_base(word) in self.forms)
            for word in words_of(caption)
        )


@dataclass(frozen=True)
class Companions:
    """The request's words beside its heads, by what proves them."""

    shown: tuple[Shown, ...] = ()
    # Asked for, but the captions never say it of the subject: it filters nothing, out loud.
    unsaid: tuple[str, ...] = ()
    # The phrases that say whose place it is ("in our garden"): the homes prove those.
    places: tuple[str, ...] = ()
    reasons: tuple[Reason, ...] = ()


def shown_forms(word: str, lexicon: Lexicon) -> frozenset[str]:
    """The words a caption may write for it: its own forms, WordNet's other names, its
    adjectives ("snow": snowy), and a thing's or a place's own kinds and parts."""
    base = lexicon.noun_base(word) or word
    forms = {word, base, *lexicon.synonyms(base), *lexicon.derived_adjectives(base)}
    if word.endswith("ing") and (verb := lexicon.verb_base(word)):
        forms.add(verb)
    doing = lexicon.doings(word)
    if lexicon.noun_file(base) in _NAMED_BY_KINDS or lexicon.is_time_of_day(base):
        forms |= {r.word for r in lexicon.relatives(base) if not r.shared_with}
    return doing | {form for form in forms if form == word or not lexicon.is_human(form)}


@dataclass(frozen=True)
class _Beside:
    word: str
    # The noun it narrows ("birthday" of "cake"); None is a thing or a place of its own.
    narrows: str | None


def companions(
    parts: Sequence[tuple[Sequence[str], str | None]],
    skipped: Collection[str],
    index: CaptionWords,
    lexicon: Lexicon,
    *,
    dated: bool = False,
) -> Companions:
    """What the parts of a phrase, each with its head noun, ask to see beside the heads.

    A noun after a preposition ("on the beach") is asked for as it is, so a library that never
    shows the two together makes no film. A word before a noun ("birthday cake") narrows it as a
    quality does: only when captions say it. A time of day the captions never write filters
    nothing, since the captioner did not look for it. Whatever filters nothing is `unsaid`.
    """
    heads = [head for _, head in parts if head]
    places: list[str] = []
    found: list[tuple[_Beside, tuple[str, ...]]] = []
    unsaid: list[str] = []
    for number, (part, head) in enumerate(parts):
        last = number == len(parts) - 1
        for preposition, stretch, measured in _stretches(part):
            beside = _beside(stretch, head, skipped, lexicon, measured=measured, dated=dated)
            if (
                (preposition and _says_whose(stretch, beside))
                or _says_home(preposition, stretch)
                or _is_ours(stretch, lexicon)
            ):
                places.append(" ".join((preposition, *stretch)).strip())
            if preposition == _VANTAGE:
                unsaid += [one.word for one in beside]
                continue
            alone = len(heads) < 2 or (last and head not in stretch)
            found += [(one, _goes_with(head, alone)) for one in beside if one.word not in heads]
    shown, unsaid_too = _sorted_by_captions(found, index, lexicon)
    silent = tuple(word for word in dict.fromkeys((*unsaid, *unsaid_too)) if word not in shown)
    return Companions(
        tuple(shown.values()),
        silent,
        tuple(dict.fromkeys(places)),
        _reasons(shown, silent),
    )


def _sorted_by_captions(
    found: Sequence[tuple[_Beside, tuple[str, ...]]], index: CaptionWords, lexicon: Lexicon
) -> tuple[dict[str, Shown], list[str]]:
    shown: dict[str, Shown] = {}
    unsaid: list[str] = []
    for one, of in found:
        asked = Shown(one.word, shown_forms(one.word, lexicon), of)
        if _filters(asked, one, index, lexicon):
            shown.setdefault(one.word, asked)
        else:
            unsaid.append(one.word)
    return shown, unsaid


def _goes_with(head: str | None, all_heads: bool) -> tuple[str, ...]:
    # "beaches and pools at night" says the night of both; any other word is its part's.
    return () if all_heads or head is None else (head,)


def _says_whose(stretch: Sequence[str], beside: Sequence[_Beside]) -> bool:
    mine = not FIRST_PERSON.isdisjoint(stretch)
    return mine and any(one.narrows is None for one in beside)


def _is_ours(stretch: Sequence[str], lexicon: Lexicon) -> bool:
    # "Our garden" is the one at home even when the garden is the subject; "our city trip" is a
    # trip.
    return not FIRST_PERSON.isdisjoint(stretch[:-1]) and lexicon.is_place(stretch[-1])


def _says_home(preposition: str, stretch: Sequence[str]) -> bool:
    # "The snow at home": the homes prove it, and no caption says it. "On the house" is a roof.
    if preposition not in _AT_A_PLACE:
        return False
    mine = not FIRST_PERSON.isdisjoint(stretch)
    return any(word in HOMES and (mine or word != "place") for word in stretch)


def _reasons(shown: Collection[str], unsaid: Sequence[str]) -> tuple[Reason, ...]:
    rule = "a photo can show it, so its caption must say it too"
    reasons = [Reason(word, rule, word) for word in shown]
    if unsaid:
        reasons.append(Reason(", ".join(unsaid), UNSAID, "filters nothing"))
    return tuple(reasons)


def _filters(asked: Shown, beside: _Beside, index: CaptionWords, lexicon: Lexicon) -> bool:
    if beside.narrows is not None:
        noun = Shown(beside.narrows, shown_forms(beside.narrows, lexicon))
        return index.says_both(asked, noun, lexicon)
    if lexicon.is_time_of_day(beside.word):
        return any(index.knows(form) for form in asked.forms)
    return True


def _stretches(part: Sequence[str]) -> list[tuple[str, list[str], bool]]:
    """The part cut at its prepositions: each stretch, the word before it, and whether "of"
    follows (a "top" of a hill, a "side" of a road)."""
    found: list[tuple[str, list[str], bool]] = [("", [], False)]
    for word in part:
        if word in PREPOSITIONS:
            before, stretch, _ = found[-1]
            found[-1] = (before, stretch, word == "of")
            found.append((word, [], False))
        else:
            found[-1][1].append(word)
    return [entry for entry in found if entry[1]]


def _beside(
    stretch: Sequence[str],
    head: str | None,
    skipped: Collection[str],
    lexicon: Lexicon,
    *,
    measured: bool,
    dated: bool,
) -> list[_Beside]:
    nouns = [
        word
        for at, word in enumerate(stretch)
        if word not in skipped and _can_be_seen(word, stretch[at + 1 :], lexicon, dated=dated)
    ]
    if not nouns and head not in stretch:
        return []
    lead = head if head in stretch else nouns[-1]
    found: list[_Beside] = []
    for word in nouns:
        if word == head:
            continue
        own = word == lead and not measured
        own = own and (lexicon.noun_file(word) in _SEEN or lexicon.is_time_of_day(word))
        narrowed = head if word == lead else lead
        if own or narrowed:
            found.append(_Beside(word, None if own else narrowed))
    return found


def _can_be_seen(word: str, after: Sequence[str], lexicon: Lexicon, *, dated: bool) -> bool:
    """Whether the word may be something a photo shows: a common noun that does not date, count,
    place or name the picture, nor an adjective before its noun ("an old bridge")."""
    if word in GLUE | FIRST_PERSON | PICTURE_WORDS | HOMES or not word.isalpha():
        return False
    if not lexicon.noun_base(word) or not lexicon.is_common_word(lexicon.noun_base(word) or word):
        return False
    if lexicon.is_adjective(word) and any(lexicon.noun_base(other) for other in after):
        return False
    if lexicon.verb_base(word) == "make" or lexicon.is_travel(word):
        return False
    if lexicon.is_time_of_day(word):
        return True
    if lexicon.is_feast(word):
        return not dated
    return lexicon.noun_file(word) not in {"noun.time", "noun.quantity", "noun.person"}
