"""What a request leaves out ("no toy cars", "sans voitures"): read once, in any spaced locale.

A word asked away is never the film's subject, its place or the kind of picture it wants, so it is
taken out of the reading before anything links it, and every route to a film drops the pictures
that show it. People are not read here: `link_who` proves them by their faces.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from itertools import chain

from immich_memories.free_text import negation
from immich_memories.free_text.calendar import MONTHS, SEASONS, YearlyDays, days_of
from immich_memories.free_text.caption_words import KINDS, shows_any, shows_kind
from immich_memories.free_text.facts import THE_PICTURES, LibraryFacts, link_facts
from immich_memories.free_text.function_words import FUNCTION_WORDS
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPicture, LibraryView
from immich_memories.free_text.linking import FIRST_PERSON, GLUE, Household, Reason, WhoLink
from immich_memories.free_text.pool_questions import tally
from immich_memories.free_text.reading import Asker, Reading, choose_several, words_of
from immich_memories.free_text.subject import english_phrase

_LEAVE_OUT = """Which of these phrases from the request name what the owner asks to leave out of the
film? None when the request excludes nothing. Reason first. Return JSON."""
_MOST_LEFT_OUT = 4
_MOST_OFFERED = 40
_LONGEST = 3
# Markers an English request uses; any other locale's says the phrase needs English.
_ENGLISH_MARKERS = frozenset({"no", "not", "without", "none", "except", "excluding"})
# A season or a month asked away is left out by its days: no caption has to say it.
_CALENDAR = {name.lower(): name for name in (*SEASONS, *MONTHS)} | {"fall": "autumn"}
_NO_THING = GLUE | FIRST_PERSON | {"any"}
_TOKEN = re.compile(r"[\w'’-]+|[,;.!?]")
_SENTENCE_ENDS = frozenset(";.!?")


@dataclass(frozen=True)
class LeftOut:
    """What the request asked away, besides people."""

    # In English, the captions' language: what a caption must not show.
    phrases: tuple[str, ...] = ()
    # The days a season or a month asked away covers, of every year.
    seasons: tuple[YearlyDays, ...] = ()
    # The request without the words that ask something away, and those words alone.
    kept_request: str = ""
    removed: str = ""
    # The places, kinds of picture and sharpness the library itself holds ("no videos").
    facts: LibraryFacts = field(default_factory=LibraryFacts)
    reason: Reason | None = None

    def shows(self, picture: LibraryPicture) -> bool:
        """Whether the picture shows something the request left out."""
        return (
            shows_any(self.phrases, picture.caption or "")
            or any(days.holds(picture.taken_at.date()) for days in self.seasons)
            or bool(self.facts.places and self.facts.placed(picture))
            or bool(self.facts.picture_kinds and self.facts.of_kind(picture))
            or bool(self.facts.sharpness and picture.sharpness and self.facts.sharp_enough(picture))
        )

    def besides(self, own: Iterable[str]) -> LeftOut:
        """The same, without a phrase that is only the request's own subject: "our cat, not
        the neighbour's cats" still films a cat."""
        own = tuple(own)
        kept = tuple(phrase for phrase in self.phrases if not shows_any((phrase,), " ".join(own)))
        return replace(self, phrases=kept)


@dataclass(frozen=True)
class _Word:
    text: str
    # The negation marker this word stands after in its sentence, by its index; None before one.
    after: int | None


def _read(request: str) -> list[_Word]:
    words: list[_Word] = []
    after: int | None = None
    for token in _TOKEN.findall(negation.elide(request)):
        if token in _SENTENCE_ENDS:
            after = None
        elif negation.is_negation(token):
            after = len(words)
        words.append(_Word(token, after))
    return words


def left_out(
    request: str, asker: Asker, *, proven: Iterable[str] = ()
) -> tuple[tuple[str, ...], Reason | None]:
    """The phrases the request asks to leave out, as it wrote them, picked by the model.

    Only what follows a negation is offered: asked over the whole request, the model left out
    the subject itself ("garden" out of "our garden"). Nothing is asked when nothing is
    negated, nor about the `proven` words, which faces settle.
    """
    settled = frozenset(proven)
    runs: list[list[str]] = [[]]
    for word in _read(request):
        text = word.text.lower()
        if (
            word.after is None
            or negation.is_negation(text)
            or text in settled
            or text in FUNCTION_WORDS - GLUE
            or not text[0].isalpha()
        ):
            runs.append([])
        elif len(text.rstrip("'’")) > 1 or text.isalpha():  # an elided "d'" is no word
            runs[-1].append(text)
    grams = [
        " ".join(run[at : at + size])
        for run in runs
        for size in range(1, _LONGEST + 1)
        for at in range(len(run) - size + 1)
        if not all(w in _NO_THING or negation.is_article(w) for w in run[at : at + size])
    ]
    offered = list(dict.fromkeys(grams))[:_MOST_OFFERED]
    if not offered:
        return (), None
    picked, votes = choose_several(
        asker, _LEAVE_OUT, {"owner_request": request}, offered, most=_MOST_LEFT_OUT
    )
    return tuple(picked), Reason(
        " ".join(chain.from_iterable(runs)),
        f"only what follows a negation; the model picked ({tally(votes)})",
        f"leave out {', '.join(picked)}" if picked else "nothing left out",
    )


def read_left_out(
    request: str,
    who: WhoLink,
    household: Household,
    lexicon: Lexicon,
    asker: Asker,
) -> LeftOut:
    """What the request leaves out besides people, each phrase in the captions' English."""
    proven = _people_said(request, who, household, lexicon)
    picked, reason = left_out(request, asker, proven=proven)
    if not picked or reason is None:
        return LeftOut(kept_request=request, reason=reason)
    english = {phrase: _in_english(request, phrase, lexicon, asker) for phrase in picked}
    # "Sans personne sur les photos": the photos are where nobody is, not what goes.
    picked = tuple(p for p in picked if not set(words_of(english[p])) <= _NO_THING | THE_PICTURES)
    if not picked:
        return LeftOut(kept_request=request, reason=replace(reason, outcome="nothing left out"))
    phrases = tuple(
        dict.fromkeys(form for p in picked for form in _in_captions(english[p], lexicon))
    )
    kept, removed = _cut(request, picked)
    return LeftOut(
        phrases=phrases,
        seasons=tuple(
            days_of(name, household.hemisphere)
            for phrase in phrases
            if (name := _CALENDAR.get(phrase))
        ),
        kept_request=kept,
        removed=removed,
        reason=replace(reason, outcome=f"leave out {', '.join(phrases)}"),
    )


def _people_said(request: str, who: WhoLink, household: Household, lexicon: Lexicon) -> set[str]:
    """The request's words for people, which faces settle."""
    people = household.people
    proven = {word for person in people.values() for word in words_of(person.name)}
    roles = [role for person in who.absent_present if (role := people[person].role)]
    proven |= {
        word
        for word in words_of(negation.elide(request))
        if negation.request_kind_of(word, negated=True)
        in {"people", who.absent_company or "people"}
        or any(lexicon.names_role(word, role) for role in roles)
        or word in who.words
    }
    return proven


def nobody_by_their_faces(who: WhoLink, gone: LeftOut) -> tuple[WhoLink, LeftOut]:
    """The people asked away in words only the reader's English knew ("pas de monde"), handed to
    the one check that sees faces: a caption alone lets through whoever it does not name."""
    kinds = [phrase for phrase in gone.phrases if phrase in KINDS]
    if not kinds:
        return who, gone
    kind = "people" if "people" in kinds else kinds[0]
    absent = who.absent_company if who.absent_company in (kind, "people") else kind
    phrases = tuple(phrase for phrase in gone.phrases if phrase != absent)
    return replace(who, absent_company=absent), replace(gone, phrases=phrases)


def with_library_facts(gone: LeftOut, view: LibraryView, lexicon: Lexicon) -> LeftOut:
    """The same, with the library's own fields its words name (a place, a kind of picture)."""
    if not gone.removed:
        return gone
    return replace(gone, facts=link_facts(gone.removed, view, lexicon))


def without_left_out(reading: Reading, gone: LeftOut) -> Reading:
    """The reading with the words asked away taken out of what the film shows, when and where.

    The reader files "without the dog" under what the photos show, and a film of the dog is
    the opposite of the request. A word the request also says elsewhere stays.
    """
    if not gone.removed:
        return reading
    kept = set(words_of(gone.kept_request.lower()))

    def stripped(spans: tuple[str, ...]) -> tuple[str, ...]:
        said = (" ".join(w for w in words_of(negation.elide(span)) if w in kept) for span in spans)
        return tuple(span for span in said if span)

    return replace(
        reading,
        what=stripped(reading.what),
        when=stripped(reading.when),
        where=stripped(reading.where),
    )


def _in_english(request: str, phrase: str, lexicon: Lexicon, asker: Asker) -> str:
    markers = {
        word.text.lower() for word in _read(request) if negation.is_negation(word.text.lower())
    }
    known = all(
        word in GLUE
        or lexicon.noun_base(word)
        or lexicon.verb_base(word)
        or lexicon.is_adjective(word)
        for word in words_of(phrase)
    )
    if known and markers <= _ENGLISH_MARKERS:
        return phrase
    return english_phrase(request, phrase, asker) or phrase


def _in_captions(phrase: str, lexicon: Lexicon) -> tuple[str, ...]:
    """The phrase as a caption shows it: without its articles, a word for people as its kind,
    and a noun's adjective too ("snow": "a snowy street")."""
    said = words_of(phrase)
    kinds = {
        word: negation.request_kind_of(word, negated=True)
        # "Babies" asks children away, and so does a boy or a girl.
        or ("children" if shows_kind(word, "children") else None)
        for word in said
    }
    # "Pas de monde" comes back as "no people": the words around the people say nothing.
    words = [word for word in said if word not in _NO_THING and word not in FUNCTION_WORDS]
    kind = next((kinds[word] for word in said if kinds[word]), None)
    if kind and all(kinds[word] for word in words):
        return (kind,)
    if len(words) != 1:
        return (" ".join(words),) if words else ()
    return (words[0], *sorted(lexicon.derived_adjectives(words[0])))


def _cut(request: str, picked: Iterable[str]) -> tuple[str, str]:
    """The request in two: what it keeps, and each picked phrase with the negation before it."""
    words = _read(request)
    texts = [word.text.lower() for word in words]
    gone: set[int] = set()
    for phrase in picked:
        said = phrase.split()
        for at in range(len(texts) - len(said) + 1):
            after = words[at].after
            if after is None or texts[at : at + len(said)] != said:
                continue
            gone |= set(range(at, at + len(said)))
            # The marker and any article or adjective up to the phrase go with it.
            if "," not in texts[after:at]:
                gone |= set(range(after, at))
    kept = " ".join(word.text for n, word in enumerate(words) if n not in gone)
    return kept, " ".join(word.text for n, word in enumerate(words) if n in gone)
