"""The subject: what the request's photos show, by grammar and WordNet first, the model's vote last.

A phrase's subject is led by its head noun: the last noun before a prepositional phrase ("the
skyline from the bridge": skyline), past words for the picture ("pictures of our cat": cat), one
per coordinated part ("beaches and pools"). Its other nouns narrow it (`companions`). Words for
the picture itself, for people, for a trip and a trailing time phrase are never the subject:
facts, faces, the homes and dates prove those.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import pairwise

from immich_memories.free_text.companions import HOMES, CaptionWords, Companions, Shown, companions
from immich_memories.free_text.facts import PICTURE_WORDS
from immich_memories.free_text.function_words import FUNCTION_WORDS
from immich_memories.free_text.lexicon import Lexicon, Relative
from immich_memories.free_text.linking import (
    FIRST_PERSON,
    GLUE,
    PREPOSITIONS,
    Household,
    Reason,
    time_cut,
)
from immich_memories.free_text.negation import is_exclusive, is_skip_word, request_kind_of
from immich_memories.free_text.people import is_unknown, unknown_words
from immich_memories.free_text.reading import (
    Asker,
    Reading,
    ask_again_if_cut,
    choose,
    choose_several,
    covered,
    object_schema,
    question,
    words_of,
)

_COORDINATORS = frozenset({"and", "or"})
# WordNet handles time periods; its first sense of day is a time unit, not a period.
_CONTAINER_HEADS = frozenset({"day", "walk", "trip", "moment", "time"})

_MAIN = """Which of these words name what the owner's photos must mainly show, for this request?
A photo that shows only the other words does not belong. Pick one to four. Reason first. Return
JSON."""
_MOST_MAIN = 4
_KIND = (
    """What is the owner's photos' main subject (subject)? Pick one. Reason first. Return JSON."""
)
PLACE = "a place"
_KINDS = (PLACE, "an animal", "a thing", "an activity or event")
_PEOPLE_RULE = (
    "a word for people: faces prove people; only a word you wrote or the doer of an activity "
    "you asked for counts"
)
_QUALITY = """The owner's request puts a quality word before its subject. Does that quality narrow
which ones belong in the film, or is it inherent to the entire subject category? Compare
against the subject WITHOUT the quality: could an instance lack it? If yes, it narrows. Do not
assume the quality just because the owner requested it. Judge only the supplied subject, not
other coordinated subjects. Pick one. Give a brief reason. Return JSON."""
_NARROWS = "it narrows which ones belong"
_QUALITIES = (_NARROWS, "every one the request means has it anyway")
_IN_ENGLISH = """The photos' captions are written in English. The owner's request may be in another
language. Translate the phrase into English, with the meaning it has in the request. Keep
singular or plural. Reason first. Return JSON."""
_LONGEST_PHRASE = 160
# How many words the reading may leave out between two phrases of one subject ("flowers" [at
# the] "market").
_LONGEST_GAP = 3


@dataclass(frozen=True)
class SubjectWords:
    """The request's own subject words, as written."""

    # The head noun of each coordinated part: what `link_where` leaves out of a place phrase.
    heads: tuple[str, ...] = ()
    # The heads and the nouns an asked activity forms ("hiking": hike, hiker).
    words: tuple[str, ...] = ()
    reasons: tuple[Reason, ...] = ()
    # Each part as written, with its head noun (None: people, picture words, a trip).
    parts: tuple[tuple[tuple[str, ...], str | None], ...] = ()
    # The request names a trip or holidays and nothing else to show ("our trip in 2024").
    travels: bool = False


def subject_words(
    reading: Reading,
    household: Household,
    lexicon: Lexicon,
    *,
    proven: Collection[str] = (),
    only_when: bool = False,
) -> SubjectWords:
    """The head noun of each coordinated part of the what-spans, by grammar and WordNet.

    `proven` words are already the date or the place, so none of them heads a phrase;
    `only_when` says a lone period of time ("weekends") is no subject either, as the request's
    dates or its people are the film.
    """
    skipped = FUNCTION_WORDS | PICTURE_WORDS | people_words(reading, household, lexicon)
    skipped |= set(proven)
    heads: list[str] = []
    found: list[str] = []
    reasons: list[Reason] = []
    parts: list[tuple[tuple[str, ...], str | None]] = []
    travels = False
    for span in reading.what:
        cut = _parts(time_cut(span, lexicon))
        uncut = _parts(span)
        for number, whole in enumerate(cut):
            head, activity, why = _part_head(whole, skipped, lexicon)
            if head and only_when and lexicon.is_calendar(head[0]):
                rule = "a period of time, and nothing else to show: dates and faces choose"
                why = [Reason(" ".join(whole), rule, "no subject")]
                head, activity = [], []
            reasons += why
            if head and lexicon.is_travel(head[0]):
                travels = True
                head, activity = [], []
            heads += head
            found += head + activity
            parts.append((tuple(uncut[number]), head[0] if head else None))
    found = list(dict.fromkeys(found))
    said = " | ".join(reading.what)
    outcome = f"subject words {', '.join(found)}" if found else "no subject"
    if travels and not found:
        outcome = "no subject: a trip is when you were away, not something a caption shows"
    rule = (
        "the head noun or a generic container's modifier, plus WordNet noun forms; words for "
        "people or the picture itself are skipped"
    )
    return SubjectWords(
        heads=tuple(dict.fromkeys(heads)),
        words=tuple(found),
        reasons=(Reason(said, rule, outcome), *reasons),
        parts=tuple(parts),
        travels=travels and not found,
    )


def _part_head(
    whole: Sequence[str], skipped: frozenset[str], lexicon: Lexicon
) -> tuple[list[str], list[str], list[Reason]]:
    """One part's head noun, the nouns its activity forms, and why a modifier replaced it."""
    reasons: list[Reason] = []
    part = _head_phrase(whole, skipped, lexicon)
    people = _people_in(part, lexicon)
    subject_tokens = [
        word
        for word in part
        if word not in skipped and word not in people and not is_skip_word(word)
    ]
    if part[-1] in PICTURE_WORDS:
        subject_tokens = [word for word in subject_tokens if not lexicon.is_adjective(word)]
    head, activity = _head_of(subject_tokens, lexicon)
    if modifier := _container_modifier(part, head, lexicon):
        container = head[0] if head else "picture words"
        head, activity = [modifier], sorted(lexicon.derived_nouns(modifier))
        reasons.append(
            Reason(
                " ".join(part),
                f"modifier {modifier} carries the subject of generic {container}; "
                "its noun forms come from WordNet",
                f"subject words {', '.join(dict.fromkeys(head + activity))}",
            )
        )
    return head, activity, reasons


def _people_in(part: Sequence[str], lexicon: Lexicon) -> frozenset[str]:
    """The part's words for people: never its subject, whichever span the reading filed them in.

    Faces prove people and the who-span carries them. A reading that files "landscapes without
    people" or "kids at the beach" under what alone must not make the people word the head
    (#2724). WordNet does not know the bare "people" or "gens" as human, so the curated people
    words of every locale decide too.
    """
    return frozenset(
        word
        for word in part
        if lexicon.is_human(word) or request_kind_of(word, negated=True) is not None
    )


def recover_undated_subject(reading: Reading, lexicon: Lexicon) -> Reading:
    """Keep a visible modifier when a time-labelled container supplied no calendar bound."""
    recovered = []
    for span in reading.when:
        for part in _parts(span):
            head, _ = _head_of([word for word in part if word not in GLUE | PICTURE_WORDS], lexicon)
            if _container_modifier(part, head, lexicon):
                recovered.append(" ".join(part))
    return replace(reading, what=tuple(dict.fromkeys((*reading.what, *recovered))))


def _head_phrase(part: Sequence[str], skipped: frozenset[str], lexicon: Lexicon) -> list[str]:
    """The stretch of the part its head noun stands in: the first one, up to a preposition, whose
    head names a thing. The noun before a prepositional phrase heads it ("the skyline from the
    bridge"); a stretch of only picture words, people or a generic container ("a walk in the
    forest") passes the head on. None names a thing: the whole part, as written."""
    stretches: list[list[str]] = [[]]
    for word in part:
        if word in PREPOSITIONS:
            stretches.append([])
        else:
            stretches[-1].append(word)
    people = _people_in(part, lexicon)
    for stretch in stretches:
        tokens = [
            word
            for word in stretch
            if word not in skipped and word not in people and not is_skip_word(word)
        ]
        head, _ = _head_of(tokens, lexicon)
        if head and _names_a_thing(head[0], lexicon):
            return stretch
    return list(part)


def _names_a_thing(word: str, lexicon: Lexicon) -> bool:
    if _is_container(word, lexicon):
        return False
    return bool(lexicon.noun_base(word) or lexicon.verb_base(word) or is_unknown(word, lexicon))


def _is_container(word: str, lexicon: Lexicon) -> bool:
    return lexicon.is_time_period(word) or lexicon.noun_base(word) in _CONTAINER_HEADS


def _container_modifier(words: Sequence[str], head: list[str], lexicon: Lexicon) -> str | None:
    if head:
        if not _is_container(head[0], lexicon):
            return None
        words = words[: words.index(head[0])]
    elif len(words) > 1 and words[-1] in PICTURE_WORDS:
        # A measured quality ("blurry pictures") already belongs to the facts filter.
        words = words[-2:-1]
        if words[0] in PICTURE_WORDS:
            return None
    else:
        return None
    # "In" is an adjective to WordNet: "photos in March" is no film of "in".
    words = [word for word in words if word not in FUNCTION_WORDS]
    return next((word for word in reversed(words) if lexicon.is_adjective(word)), None)


def _naming_a_thing(nouns: list[str], lexicon: Lexicon) -> list[str]:
    # A season or a time of day says when the photos were taken, which dates prove: it heads
    # the phrase only when nothing else does ("rainy weekends"), never "the harbour at dusk".
    nouns = [word for word in nouns if not lexicon.is_time_period(word)] or nouns
    # "Our mountain trip" shows mountains; the trip only says when and why.
    return [word for word in nouns if not lexicon.is_travel(word)] or nouns


def _head_of(words: Sequence[str], lexicon: Lexicon) -> tuple[list[str], list[str]]:
    # A word WordNet does not hold is a noun, as in caption grammar: "app" is newer than 2006.
    nouns = [word for word in words if lexicon.noun_base(word) or is_unknown(word, lexicon)]
    nouns = _naming_a_thing(nouns, lexicon)
    # "bread making": the -ing word names the doing and the noun before it what is photographed;
    # the making itself adds nothing (a maker is no subject).
    doing_of = None
    if len(nouns) > 1 and _is_doing(nouns[-1], lexicon):
        doing_of, nouns = nouns[-1], nouns[:-1]
    activity = [
        noun
        for word in words
        if word != doing_of and _is_doing(word, lexicon)
        for noun in sorted(lexicon.derived_nouns(word) - {word})
    ]
    # With no noun, the last verb names the subject: "partying" is asked for as it is written.
    doing = [word for word in words if lexicon.verb_base(word)]
    head = nouns[-1:] or doing[-1:]
    if not head:
        head = [word for word in words if lexicon.is_adjective(word)][-1:]
        activity += sorted(lexicon.derived_nouns(head[0])) if head else []
    return head, activity


def _is_doing(word: str, lexicon: Lexicon) -> bool:
    return word.endswith("ing") and lexicon.verb_base(word) is not None


def people_words(reading: Reading, household: Household, lexicon: Lexicon) -> frozenset[str]:
    """Words that mean people, never the subject: faces prove people, not a caption's noun.

    The owner's first-person words, the people file's names anywhere in the request, and the
    who-spans' words for people ("friends"). A who-span's other words stay: the reading also
    puts "the cars" under who, and a car is still the subject.
    """
    names = {word for person in household.people.values() for word in words_of(person.name)}
    who = {
        word.removesuffix("'s").removesuffix("’s")
        for span in reading.who
        for word in words_of(span)
    }
    return frozenset(FIRST_PERSON | names | {word for word in who if lexicon.is_human(word)})


def _parts(phrase: str) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    for word in words_of(phrase):
        if word in _COORDINATORS:
            parts.append([])
        else:
            parts[-1].append(word)
    return [part for part in parts if part]


@dataclass(frozen=True)
class Subject:
    """What the request's photos show, each word with the reason it was kept or dropped."""

    heads: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    # The request's own words of a what-phrase the reader put in English: the subject as
    # written, which a place phrase or a printed-text question leaves out like the heads.
    written: tuple[str, ...] = ()
    # What a photo must mainly show to belong.
    main: tuple[str, ...] = ()
    # Its own kinds and parts (and, for a place, the parts it inherits): the subject too.
    extent: tuple[str, ...] = ()
    # The other candidates: a photo may show them, they cannot make it belong.
    also: tuple[str, ...] = ()
    # The WordNet relatives offered, each with its label ("part of house").
    relatives: Mapping[str, str] = field(default_factory=dict)
    # What else each picture must show ("night" of "the city at night"), what the captions could
    # not say, and the phrases about whose place it is.
    beside: Companions = field(default_factory=Companions)
    # Nothing to show but a trip: the pictures taken away from home.
    travels: bool = False
    # "a place", "an animal", "a thing" or "an activity or event"; asked only when an inherited
    # part depends on it.
    kind: str | None = None
    # The model's votes per candidate over its three answers; empty when nothing was asked.
    votes: Mapping[str, int] = field(default_factory=dict)
    reasons: tuple[Reason, ...] = ()

    @property
    def shown(self) -> tuple[Shown, ...]:
        """What each picture must show beside the main subject."""
        return self.beside.shown

    @property
    def said(self) -> tuple[str, ...]:
        """The request's words the subject accounts for: no place or printed text to look for."""
        beside = (*(asked.word for asked in self.shown), *self.beside.unsaid)
        return tuple(dict.fromkeys((*self.heads, *beside, *self.written)))


def build_subject(
    reading: Reading,
    household: Household,
    captions: Iterable[str | None],
    lexicon: Lexicon,
    asker: Asker,
    *,
    dated: bool = False,
    somebody: bool = False,
    named: Collection[str] = (),
) -> Subject:
    """The request's subject: its own words by grammar, the main subject by the model's vote.

    Candidates are the request's subject words and the WordNet kinds and parts of their heads
    that the library's captions use; a word for people is offered only when the request says
    it or it names the doer of an asked activity (hiker for hiking). The model picks the main
    subject, three times in three orders, a word two answers pick is kept; none kept, the
    request's own subject words stand. The main subject's own kinds and parts count as the
    subject; a part it only inherits (a wheel is any wheeled vehicle's) counts for a place,
    whose GPS proves which one, and the model says whether the subject is a place.

    Everything else the request asks to see narrows it (`companions`), whichever part the
    reading filed it under: "the city at night" is a city and a night. `dated` says the
    request's dates are known, so a feast is a day and not a look; `somebody` that it is about
    someone recognised by their face; `named` are the words the library's place names prove.
    """
    index = CaptionWords(captions)
    placed = frozenset(named)
    proven, timed = _already_read(reading, placed, lexicon, dated=dated)
    whole, others = _whole_phrases(reading, dated=dated)
    in_english = partial(
        in_caption_language,
        household=household,
        index=index,
        lexicon=lexicon,
        asker=asker,
        proven=proven,
        foreign=_in_another_language(reading, household, index, lexicon, named=placed),
    )
    # The dates already read these words; alone they call for no translation.
    named = {*named, *timed}
    english, written, read_in_english = in_english(replace(reading, what=whole), named=named)
    # Home and the calendar are proven without captions, so nothing asks what they mean here.
    settled = {word for phrase in others for word in words_of(phrase) if _proven(word, lexicon)}
    around, written_around, around_in_english = in_english(
        replace(reading, what=others), named={*named, *settled}
    )
    written = tuple(dict.fromkeys((*written, *written_around)))
    found = subject_words(english, household, lexicon, proven=proven, only_when=dated or somebody)
    reasons = [*found.reasons, *read_in_english, *around_in_english]
    beside = _beside(found, around, reading, household, index, lexicon, dated=dated, named=placed)
    reasons += beside.reasons
    allowed = _people_rule(reading, household, lexicon)
    relatives, candidates, labels = _candidates(found, allowed, index, lexicon, reasons)
    main, votes = _vote_main(reading.request, candidates, labels, asker, reasons)
    if not main and (own := [word for word in found.words if allowed(word)]):
        main = own
        reasons.append(
            Reason(
                "", "nothing left of the model's pick", f"your own subject words: {', '.join(own)}"
            )
        )
    main = _qualities(reading.request, main, index, lexicon, asker, reasons)
    extent, kind = _extent(reading.request, main, relatives, candidates, lexicon, asker, reasons)
    _add_forms(extent, found.heads, main, lexicon)
    return Subject(
        heads=found.heads,
        words=found.words,
        written=written,
        main=tuple(main),
        extent=tuple(extent),
        also=tuple(word for word in candidates if word not in main and word not in extent),
        relatives=labels,
        kind=kind,
        beside=beside,
        travels=found.travels and not beside.shown,
        votes=dict(votes),
        reasons=tuple(reasons),
    )


def _add_forms(
    extent: list[str], heads: Sequence[str], main: Sequence[str], lexicon: Lexicon
) -> None:
    for head in heads:
        if lexicon.is_adjective(head) and not lexicon.noun_base(head):
            forms = {head} | lexicon.derived_nouns(head)
            if forms.intersection(main):
                extent.extend(sorted(forms - set(main) - set(extent)))
    # "the snow" is also "snowy" in a caption (#2140): its adjective forms are the subject too.
    for noun in main:
        extent.extend(sorted(lexicon.derived_adjectives(noun) - set(main) - set(extent)))


def _already_read(
    reading: Reading, placed: Collection[str], lexicon: Lexicon, *, dated: bool
) -> tuple[set[str], set[str]]:
    """The words the date or the place already uses, so none of them is what the photos show, and
    every word of the request's dates."""
    timed = {word for span in reading.when for word in words_of(span)} if dated else set()
    shown = {word for span in reading.what for word in words_of(span)}
    proven = {word for word in timed if _only_dates(word, lexicon, shown)}
    return proven | {word for word in placed if not lexicon.is_common_word(word)}, timed


def _whole_phrases(reading: Reading, *, dated: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The request's phrases about what the photos show, whole, and those that only say where.

    The reading files one phrase under several parts ("flowers" what, "the market" where), and
    each word of it narrows the film, so the parts that touch are joined again. A phrase of time
    words alone counts only when it gave no dates ("at night").
    """
    tokens = words_of(reading.request)
    what = covered(tokens, reading.what)
    where = covered(tokens, reading.where)
    held = sorted(what | where | covered(tokens, reading.when))
    runs: list[list[int]] = []
    for index in held:
        gap = tokens[runs[-1][-1] + 1 : index] if runs else []
        if runs and len(gap) <= _LONGEST_GAP and not any(is_skip_word(word) for word in gap):
            runs[-1] += range(runs[-1][-1] + 1, index + 1)
        else:
            runs.append([index])
    joined = [(set(run), " ".join(tokens[i] for i in run)) for run in runs]
    whole = [phrase for run, phrase in joined if run & what]
    # A phrase the request does not hold word for word (a word asked away was taken out).
    whole += [span for span in reading.what if not covered(tokens, (span,))]
    others = [phrase for run, phrase in joined if not run & what and (run & where or not dated)]
    return tuple(whole), tuple(others)


def _only_dates(word: str, lexicon: Lexicon, shown: Collection[str]) -> bool:
    """Whether a word of the request's dates says nothing else: "août" and "March" do, a "night"
    is also what a photo shows, and so is a "wedding" the reading filed there too."""
    if is_unknown(word, lexicon) or lexicon.is_calendar(word):
        return True
    return word not in shown and not lexicon.is_time_of_day(word)


def _in_another_language(
    reading: Reading,
    household: Household,
    index: CaptionWords,
    lexicon: Lexicon,
    *,
    named: Collection[str],
) -> bool:
    """Whether the request holds a word no English dictionary, caption or name explains.

    One such word puts every phrase in English: "la mer en août" is known word by word to an
    English dictionary, all but the month.
    """
    skipped = PICTURE_WORDS | people_words(reading, household, lexicon) | set(named)
    unknown = unknown_words(reading.request, lexicon)
    return any(word not in skipped and not index.writes(word) for word in unknown)


def _proven(word: str, lexicon: Lexicon) -> bool:
    return word in HOMES or lexicon.is_time_period(word) or lexicon.is_travel(word)


def _beside(
    found: SubjectWords,
    around: Reading,
    reading: Reading,
    household: Household,
    index: CaptionWords,
    lexicon: Lexicon,
    *,
    dated: bool,
    named: Collection[str],
) -> Companions:
    parts = [*((part, None) for phrase in around.what for part in _parts(phrase)), *found.parts]
    said = [word for part, _ in parts for word in part]
    skipped = people_words(reading, household, lexicon) | _people_in(said, lexicon) | set(named)
    skipped |= {word for word in said if is_skip_word(word)}
    return companions(parts, skipped, index, lexicon, dated=dated)


def in_caption_language(
    reading: Reading,
    household: Household,
    index: CaptionWords,
    lexicon: Lexicon,
    asker: Asker,
    *,
    named: Collection[str] = (),
    proven: Collection[str] = (),
    foreign: bool = False,
) -> tuple[Reading, tuple[str, ...], tuple[Reason, ...]]:
    """The what-phrases in English, the captions' language, before the grammar picks their head.

    The grammar is English WordNet: in another language's phrase an article reads as a noun
    ("la", lanthanum) and the head goes wrong (#3199). A phrase whose head no caption writes,
    or that holds a word no caption writes and WordNet does not know, is put in English by the
    reader once, and the grammar reads its answer (#2136). A caption word counts in its WordNet
    noun forms, kinds and parts too. In a request known to be in another language (`foreign`)
    every phrase with a word of its own is put in English. The phrase's own words come back as
    written, so a place phrase or a printed-text question never reads them as something else.
    """
    skipped = FUNCTION_WORDS | PICTURE_WORDS | people_words(reading, household, lexicon)
    skipped |= set(named)
    what: list[str] = []
    written: list[str] = []
    reasons: list[Reason] = []
    for span in reading.what:
        said = words_of(span)
        heads = subject_words(
            replace(reading, what=(span,)), household, lexicon, proven=proven
        ).heads
        suspects = {word for word in heads if word not in named}
        suspects |= {word for word in said if is_unknown(word, lexicon) and word not in skipped}
        unread = _unwritten(said, suspects, index, lexicon)
        if foreign and not unread:
            unread = [word for word in said if word not in skipped and word.isalpha()]
        # "Bara katten" is only the cat: a small model reads the "bara" as something else.
        phrase = " ".join(word for word in said if not is_exclusive(word))
        english = english_phrase(reading.request, phrase, asker) if unread else None
        if not english or words_of(english) == said:
            what.append(span)
            continue
        what.append(english)
        written += [word for word in said if word not in GLUE and word not in words_of(english)]
        reasons.append(
            Reason(
                span,
                f"no caption writes {', '.join(unread)}; the reader put the phrase in "
                "English, the captions' language",
                english,
            )
        )
    return replace(reading, what=tuple(what)), tuple(dict.fromkeys(written)), tuple(reasons)


def _unwritten(
    said: Sequence[str], suspects: Collection[str], index: CaptionWords, lexicon: Lexicon
) -> list[str]:
    """The suspect words no caption writes in any of their forms."""
    return [
        word
        for word in said
        if word in suspects
        and not is_skip_word(word)
        and not any(index.knows(form) for form in _forms(word, lexicon))
    ]


def _forms(word: str, lexicon: Lexicon) -> set[str]:
    forms = {lexicon.noun_base(word) or word} | lexicon.derived_nouns(word)
    return forms | {relative.word for relative in lexicon.relatives(word)}


def english_phrase(request: str, phrase: str, asker: Asker) -> str | None:
    """The reader's English for a phrase of the request; None when it gave none."""
    got = ask_again_if_cut(
        asker,
        question(_IN_ENGLISH, {"owner_request": request, "phrase": phrase}),
        object_schema(
            reason={"type": "string", "maxLength": 200},
            english={"type": "string", "maxLength": _LONGEST_PHRASE},
        ),
        max_tokens=300,
    )
    english = " ".join(words_of(str(got.get("english") or ""))) if got else ""
    return english or None


def _candidates(
    found: SubjectWords,
    allowed: Callable[[str], bool],
    index: CaptionWords,
    lexicon: Lexicon,
    reasons: list[Reason],
) -> tuple[dict[str, Relative], list[str], dict[str, str]]:
    relatives = {
        relative.word: relative
        for head in found.heads
        for relative in lexicon.relatives(head)
        if relative.word not in found.words and index.uses(relative.word)
    }
    offered = list(dict.fromkeys([*found.words, *relatives]))
    if dropped := [word for word in offered if not allowed(word)]:
        reasons.append(Reason(", ".join(dropped), _PEOPLE_RULE, "dropped"))
    candidates = [word for word in offered if allowed(word)]
    labels = {word: relatives[word].label() for word in candidates if word in relatives}
    if labels:
        reasons.append(
            Reason(
                ", ".join(found.heads),
                "WordNet: its own kinds and parts your captions use; an inherited part says whose",
                "; ".join(f"{word} = {label}" for word, label in labels.items()),
            )
        )
    return relatives, candidates, labels


def _people_rule(reading: Reading, household: Household, lexicon: Lexicon) -> Callable[[str], bool]:
    # People are proven by faces, never by a caption's noun ("a woman", "a child" head a quarter
    # of all captions). A word for people stays only when the request says it, or WordNet forms
    # it from a word the request says: never from its words for people.
    people = people_words(reading, household, lexicon)
    said = [word for word in words_of(reading.request) if word not in people]
    formed = set(said).union(*(lexicon.derived_nouns(word) for word in said))

    def allowed(word: str) -> bool:
        return (
            not lexicon.is_human(word)
            or (lexicon.noun_base(word) or word) in formed
            or word in formed
        )

    return allowed


def _vote_main(
    request: str,
    candidates: Sequence[str],
    labels: Mapping[str, str],
    asker: Asker,
    reasons: list[Reason],
) -> tuple[list[str], Counter[str]]:
    if len(candidates) < 2:
        return list(candidates), Counter()
    data: dict[str, object] = {"owner_request": request}
    if labels:
        data["relations"] = dict(labels)
    main, votes = choose_several(asker, _MAIN, data, candidates, most=_MOST_MAIN)
    reasons.append(
        Reason(
            ", ".join(candidates),
            f"the model picked the main subject ({_tally(votes)})",
            ", ".join(main) or "no word two answers agree on",
        )
    )
    return main, votes


def _qualities(
    request: str,
    main: Sequence[str],
    index: CaptionWords,
    lexicon: Lexicon,
    asker: Asker,
    reasons: list[Reason],
) -> list[str]:
    # A stated quality narrows the subject only when the model says it narrows which ones belong
    # ("black cat"; every concert is live) and the captions say it: both, or it sets nothing.
    tokens = words_of(request)
    kept: list[str] = []
    for word in main:
        phrase = _stated_quality(tokens, word, lexicon)
        if phrase is None:
            kept.append(word)
        elif not index.says(phrase.split()[0], lexicon.noun_base(word.split()[-1]) or word):
            reasons.append(Reason(phrase, "your captions do not say it", word))
            kept.append(word)
        else:
            answer, votes = choose(
                asker,
                _QUALITY,
                {"owner_request": request, "quality": phrase.split()[0], "subject": word},
                list(_QUALITIES),
            )
            kept.append(phrase if answer == _NARROWS else word)
            reasons.append(Reason(phrase, f"the model says {answer} ({_tally(votes)})", kept[-1]))
    return list(dict.fromkeys(kept))


def _stated_quality(tokens: Sequence[str], word: str, lexicon: Lexicon) -> str | None:
    # The adjective written right before the word's noun in the request, as written.
    head = word.split()[-1]
    base = lexicon.noun_base(head) or head
    for before, token in pairwise(tokens):
        if (lexicon.noun_base(token) or token) == base and before not in GLUE:
            return f"{before} {token}" if lexicon.is_adjective(before) else None
    return None


def _extent(
    request: str,
    main: Sequence[str],
    relatives: Mapping[str, Relative],
    candidates: Sequence[str],
    lexicon: Lexicon,
    asker: Asker,
    reasons: list[Reason],
) -> tuple[list[str], str | None]:
    bases = {lexicon.noun_base(word.split()[-1]) or word.split()[-1] for word in main}
    own = [
        relatives[word]
        for word in candidates
        if word in relatives and word not in main and relatives[word].of in bases
    ]
    kind = None
    if any(relative.shared_with for relative in own):
        kind, votes = subject_kind(request, main, asker)
        reasons.append(
            Reason(
                ", ".join(main),
                f"the model said what kind of subject it is ({_tally(votes)}); a part it "
                "only inherits counts for a place",
                kind,
            )
        )
    extent = [relative.word for relative in own if not relative.shared_with or kind == PLACE]
    if extent:
        reasons.append(
            Reason(
                ", ".join(main), "its own parts and kinds are the subject too", ", ".join(extent)
            )
        )
    return extent, kind


def subject_kind(request: str, main: Sequence[str], asker: Asker) -> tuple[str, Counter[str]]:
    """What kind of subject it is ("a place", "an animal", "a thing", "an activity or event"),
    by the model's vote over the main subject's words; how its identity is proven depends on it."""
    return choose(asker, _KIND, {"owner_request": request, "subject": list(main)}, list(_KINDS))


def _tally(votes: Counter[str]) -> str:
    return ", ".join(f"{word} {count}/3" for word, count in votes.most_common()) or "no answer"
