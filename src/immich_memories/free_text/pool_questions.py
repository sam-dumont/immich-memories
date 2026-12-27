"""What the pool asks the model about the request: text only, never a picture.

Each question offers the request's own words or the library's words and is voted three times;
grammar gates each one, so a request that says nothing of the kind asks nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from datetime import date

from immich_memories.free_text.facts import PICTURE_WORDS
from immich_memories.free_text.function_words import is_function_word
from immich_memories.free_text.grammar import Captioned, is_thing, subject_head
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.linking import Reason
from immich_memories.free_text.negation import request_kind_of
from immich_memories.free_text.reading import Asker, Reading, choose, choose_several, words_of
from immich_memories.free_text.subject import PLACE, Subject, subject_kind

_SAME_AS = """Which of these words name the main subject itself too: a young one of it, another name
for it, or a kind of it? A young one or a more specific kind IS a member of the main subject
category: select its option, even though its name differs. Do not require an exact synonym.
Only words that do; none when none does. Give a brief reason, then the choices. Return JSON."""
# A word the captions put in the subject slot this often is how the library names its subjects.
_SLOT_USES = 3
_MOST_SLOT_WORDS = 40
_MOST_SAME = 6
_EVERY_ANSWER = 3


def other_names(
    request: str,
    subject: Subject,
    pictures: Iterable[Captioned],
    lexicon: Lexicon,
    asker: Asker,
) -> tuple[tuple[str, ...], Reason | None]:
    """Other names the captions give the main subject, with its stated quality carried over.

    WordNet's other names for it count as they are. For a thing, the words the captions put
    in the subject slot ("A black kitten is playing": kitten) are offered to the model,
    which picks those naming the subject too; a word for people never is (faces prove
    people). A place, an event or an activity keeps WordNet's names only: asked, the model
    names the setting around it ("landscape" for a beach), which is no narrower (#2125).
    """
    if not subject.main:
        return (), None
    taken = {word for phrase in (*subject.main, *subject.extent) for word in words_of(phrase)}
    # What is asked beside the subject ("fireworks over the river") is no other name for it.
    taken |= {form for thing in subject.shown for form in thing.forms}
    heads = [words_of(phrase)[-1] for phrase in subject.main if words_of(phrase)]
    same = [name for head in heads for name in lexicon.synonyms(head) if name not in taken]
    # WordNet files a garden and a kitchen under artifacts, and each is a place.
    things = any(
        is_thing(phrase, lexicon) and not lexicon.is_place(words_of(phrase)[-1])
        for phrase in subject.main
    )
    offered = _slot_words(subject, pictures, taken | set(same), lexicon) if things else []
    picked, votes = _voted_names(request, subject.main, offered, asker)
    # Nor may the dictionary know it as something else: an apple is no strawberry.
    same += [n for n in picked if not any(lexicon.is_another_kind(n, head) for head in heads)]
    if not same:
        return (), None
    quality = _qualities(subject.main, lexicon)
    names = tuple(dict.fromkeys(" ".join([*quality, name]) for name in same))
    rule = "WordNet's other names for it, and the caption subjects the model says name it"
    if votes:
        rule += f" ({tally(votes)})"
    return names, Reason(", ".join(subject.main), rule, ", ".join(names))


def _voted_names(
    request: str, main: Sequence[str], offered: Sequence[str], asker: Asker
) -> tuple[list[str], Counter[str]]:
    if not offered:
        return [], Counter()
    data = {"owner_request": request, "main_subject": list(main)}
    picked, votes = choose_several(asker, _SAME_AS, data, offered, most=_MOST_SAME)
    # A wrong name brings in every picture of something else ("trees" for flowers), a
    # missing one only the few captions that use it, so all three answers must agree.
    return [name for name in picked if votes[name] == _EVERY_ANSWER], votes


def _slot_words(
    subject: Subject, pictures: Iterable[Captioned], taken: set[str], lexicon: Lexicon
) -> list[str]:
    slots = Counter(head for picture in pictures if (head := subject_head(picture.caption)))
    common = [word for word, uses in slots.most_common(_MOST_SLOT_WORDS) if uses >= _SLOT_USES]
    return [
        word
        for word in dict.fromkeys([*common, *subject.also])
        if word not in taken
        and word not in PICTURE_WORDS
        and (lexicon.noun_base(word) or word) not in taken
        and not lexicon.is_human(word)
    ]


def _qualities(main: Iterable[str], lexicon: Lexicon) -> list[str]:
    # The main phrase's adjectives carry over ("black cat" and kitten: "black kitten"); a bare
    # part would make a bare kitten.
    phrase = next((words_of(p) for p in main if len(words_of(p)) > 1), [])
    return [word for word in phrase[:-1] if lexicon.is_adjective(word)]


_ONE = """Does the request follow one particular individual of its main subject (the owner's own,
the same one across the photos) or any of that kind? Pick one. Reason first. Return JSON."""
_ONE_OF_IT, _ANY_OF_IT = "one particular individual", "any of that kind"
_POSSESSIVES = frozenset({"my", "our", "his", "her", "their", "your"})


def one_particular_place(
    reading: Reading, subject: Subject, lexicon: Lexicon, asker: Asker
) -> tuple[bool, Reason]:
    """Whether the subject is one particular place ("our house"), which only GPS can prove.

    The model says what kind of subject it is when the subject did not already ask. For a
    place, grammar decides first: a plural head is any of the kind ("beaches"), a possessive
    before a singular head is one ("our house"); otherwise the model is asked.
    """
    said = ", ".join(subject.main)
    kind, votes = (
        (subject.kind, Counter())
        if subject.kind
        else subject_kind(reading.request, subject.main, asker)
    )
    how = f"the model says it is {kind} ({tally(votes)})" if votes else f"it is {kind}"
    if kind != PLACE:
        return False, Reason(said, how, "a picture without GPS stays")
    one = _one_by_grammar(reading, subject, lexicon)
    if one is None:
        answer, votes = choose(
            asker,
            _ONE,
            {"owner_request": reading.request, "subject": list(subject.main)},
            # No majority falls back to the first option: any of the kind sets no filter.
            [_ANY_OF_IT, _ONE_OF_IT],
        )
        one, how = answer == _ONE_OF_IT, f"{how}; the model says {answer} ({tally(votes)})"
    else:
        how += "; grammar: " + ("a possessive before it" if one else "a plural")
    outcome = "one particular place: a picture must carry GPS" if one else "any of that kind"
    return one, Reason(said, how, outcome)


def _one_by_grammar(reading: Reading, subject: Subject, lexicon: Lexicon) -> bool | None:
    if any((lexicon.noun_base(head) or head) != head for head in subject.heads):
        return False
    for span in reading.what or (reading.request,):
        words = [word.removesuffix("'s").removesuffix("’s") for word in words_of(span)]
        for head in subject.heads:
            if head in words:
                before = words_of(span)[: words.index(head)]
                if any(w in _POSSESSIVES or w.endswith(("'s", "’s")) for w in before):
                    return True
    return None


_PRINTED = """Which words of the request would be written on something in the photos (a club or team
name on a jersey, a brand, a sign)? Only a name the request uses that is likely printed on
things; usually none. Reason first. Return JSON."""
_MOST_PRINTED = 3
_SHORTEST_PRINTED = 3
# A written year, never a jersey number or a birthday age: only this shape, and only inside
# `when` (the reading's own date tokens), is dropped as a number (#2046).
_YEAR = re.compile(r"^(?:1[89]\d{2}|20\d{2})$")


def printed_words(
    request: str,
    when: tuple[str, ...],
    subject: Subject,
    asker: Asker,
    *,
    where: tuple[str, ...] = (),
    who: Collection[str] = (),
) -> tuple[tuple[str, ...], Reason]:
    """The request's words the model says are printed on things in the photos (read by OCR).

    A word already used for the request's own date (a year, a month name in any language: the
    reading already split it into `when`) or for the subject's own nouns is never offered: the
    model voted both in as "printed" at once, OCR then read no photo, and the pool emptied
    (#2046). A written year is dropped the same way; any other number ("ses 40 ans") is still a
    genuine candidate, a birthday banner or a jersey number. Decided in code, never asked.
    Nor is a word of the reading's `where` (GPS and place names prove a place), a word for
    people (faces prove people, and `who` already said them) or a function word: "just the
    view" has no sign saying "just", nor has "sans" one (#2138).
    """
    dated = {
        word
        for phrase in when
        for word in words_of(phrase)
        if not word.isdigit() or _YEAR.match(word)
    }
    named = {word.lower() for word in (*subject.said, *subject.words)}
    named |= {word for phrase in where for word in words_of(phrase)} | set(who)
    offered = [
        word
        for word in dict.fromkeys(words_of(request))
        if len(word) >= _SHORTEST_PRINTED
        and word not in PICTURE_WORDS
        and not is_function_word(word)
        and word not in dated
        and word not in named
        and request_kind_of(word, negated=True) is None
    ]
    if not offered:
        return (), Reason("", "no word to read", "none")
    picked, votes = choose_several(
        asker, _PRINTED, {"owner_request": request}, offered, most=_MOST_PRINTED
    )
    rule = f"the model says these are printed on things ({tally(votes)}); OCR reads them"
    return tuple(picked), Reason(", ".join(picked), rule, ", ".join(picked) or "none")


_OCCASIONS = """Does the request ask for the photos of one single occasion (one day, one event, one
trip), or of many occasions? Pick one. Reason first. Return JSON."""
_ONE_OCCASION, _MANY_OCCASIONS = "one single occasion", "many occasions"


def one_occasion(
    request: str, subject: Subject, lexicon: Lexicon, asker: Asker
) -> tuple[bool, Reason]:
    """Whether the request asks for one single occasion ("our wedding").

    A plural subject is many ("brunches"), asked of no one; otherwise the model votes.
    """
    if any((lexicon.noun_base(head) or head) != head for head in subject.heads):
        return False, Reason(", ".join(subject.heads), "grammar: a plural", _MANY_OCCASIONS)
    answer, votes = choose(
        # No majority falls back to the first option: many occasions sets no filter.
        asker,
        _OCCASIONS,
        {"owner_request": request},
        [_MANY_OCCASIONS, _ONE_OCCASION],
    )
    return answer == _ONE_OCCASION, Reason("", f"the model says ({tally(votes)})", answer)


_HOW_LONG = """The request asks for a film of one occasion that starts on date_from. How long did that
occasion itself last, by what the request says? Pick one. Reason first. Return JSON."""
_ONE_DAY, _LONGER = "one day", "longer than one day"


def lasts_one_day(request: str, start: date, asker: Asker) -> tuple[bool, Reason]:
    """Whether one occasion the request dates only by its start lasted that one day.

    "The birth of my son" starts on a date the people file holds and ends that day; "our
    honeymoon" starts on its wedding day and lasts longer.
    """
    answer, votes = choose(
        asker,
        _HOW_LONG,
        {"owner_request": request, "date_from": start.isoformat()},
        # No majority falls back to the first option: longer keeps the open window.
        [_LONGER, _ONE_DAY],
    )
    return answer == _ONE_DAY, Reason(
        "", f"the model says it lasted {answer} ({tally(votes)})", str(start)
    )


def tally(votes: Counter[str]) -> str:
    """The votes as the trace prints them."""
    return ", ".join(f"{word} {count}/3" for word, count in votes.most_common()) or "no answer"
