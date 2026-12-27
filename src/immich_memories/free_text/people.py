"""Who a request means: names, people-file roles and company words, linked to the library by code.

The people file, WordNet and the word tables are English or a name, so words for people in another
language are read in English first, as the subject is. The model puts those words in English and
picks between people one word fits; it never decides that a word is a person.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise

from immich_memories.free_text import negation
from immich_memories.free_text.caption_words import caption_kind_of
from immich_memories.free_text.function_words import FUNCTION_WORDS
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson
from immich_memories.free_text.linking import (
    FIRST_PERSON,
    GLUE,
    Household,
    Reason,
    WhoLink,
    fold,
    tally,
)
from immich_memories.free_text.reading import (
    Asker,
    ask_again_if_cut,
    choose,
    object_schema,
    question,
    words_of,
)

# "We" is the owner and their partner: "our wedding" is the two of them.
_WE = frozenset({"we", "us", "our", "ours", "ourselves"})
_POSSESSIVES = frozenset({"my", "our"})
_PARTNER_ROLE = "partner"

_WHICH_PERSON = "Which of these people does the owner's request mean? Pick one. Return JSON."
_PEOPLE_IN_ENGLISH = """The owner's request may be in another language. Say who the phrase means, in
English: a relative by the family word (husband, grandmother), anyone else by a plain noun, a name
as written. Keep my, our, singular or plural. Return JSON."""
_LONGEST_PHRASE = 160
# With one of these and only words WordNet holds, a phrase is English already.
_ENGLISH_SIGNS = frozenset({"my", "our", "the", "his", "her", "their", "your"})
# "I" is Swedish for "in" and "me" is French: in another language neither is the owner.
_FOREIGN_TOO = frozenset({"i", "me", "mine"})
# "My mother in law" is no mother: the reading splits the hyphens, so they are put back.
_IN_LAW = re.compile(r"\b(\w+)[ -]in[ -]law\b", re.IGNORECASE)
_TOKEN = re.compile(r"[\w'’]+(?:-in-law)?")

_REQUEST_TOKEN = re.compile(r"[\w'’]+(?:-in-law)?|[,;.!?]")
# How many words may stand between a negation and the name it asks away ("ohne meinen Bo"): past
# that the name belongs to something else ("no cars at Bo's wedding").
_WORDS_BEFORE_A_NAME = 1


def is_unknown(word: str, lexicon: Lexicon) -> bool:
    """Whether the dictionary holds the word as nothing at all."""
    return (
        word.isalpha()
        and not (lexicon.noun_base(word) or lexicon.verb_base(word))
        and not lexicon.is_adjective(word)
    )


def unknown_words(request: str, lexicon: Lexicon) -> frozenset[str]:
    """The request's words English does not explain: a name, or another language."""
    said = set(words_of(request)) - FUNCTION_WORDS - FIRST_PERSON
    return frozenset(word for word in said if is_unknown(word, lexicon))


@dataclass(frozen=True)
class _Company:
    """What the request says about company, no one in particular."""

    required: str | None = None
    absent: str | None = None
    exclusive: bool = False


@dataclass
class _Found:
    """Who the clauses read so far mean."""

    present: list[str] = field(default_factory=list)
    absent: list[str] = field(default_factory=list)
    # The words, as the request wrote them, that say who: no other reader takes them again.
    words: set[str] = field(default_factory=set)
    # The clauses put in English, whose "my" and "our" are the request's own ("mon", "unser").
    english: list[tuple[str, ...]] = field(default_factory=list)
    unplaced: list[str] = field(default_factory=list)
    unproven: list[str] = field(default_factory=list)
    described: list[str] = field(default_factory=list)
    company: _Company = field(default_factory=_Company)
    reasons: list[Reason] = field(default_factory=list)


def link_who(
    request: str,
    who: Sequence[str],
    household: Household,
    lexicon: Lexicon,
    asker: Asker,
    *,
    elsewhere: Collection[str] = (),
) -> WhoLink:
    """The people a request names, by grammar and the people file, never by the model's guess.

    First-person words anywhere in the request ("our wedding" reads as a what) are the owner,
    and "we" adds the partner by role. In the who spans, a name or a people-file role
    requires that person's face; a curated word for people asks for company ("children",
    "teens", "performers"), per supported locale. A span in another language is read in English,
    so a role finds the same person whatever the language. Negation on a clause of its own
    ("no humans", "sans les enfants") turns a required name or company into an absent one,
    never the other way; a double negation ("not without the kids") cancels back to
    required (#2061). The model only picks between people one word fits.

    A relative, someone of the owner's or a name nobody in the people file has is `unplaced`,
    never dropped: the film would be of anyone. `elsewhere` are the words the reading filed
    under another part too: a name there may be a place, a club or a thing.
    """
    people = household.people
    reader = _Reader(request, people, lexicon, asker, frozenset(elsewhere))
    found = _Found()
    for span in who:
        reader.read(_with_its_negation(request, span), found)
    whole = _company_in_text(request, lexicon)
    named_away, away_reasons = reader.named_away()
    if not set(named_away) <= set(found.absent):
        found.reasons += away_reasons
    found.absent += named_away
    # Asked away wins: a span the reader cut short of its negation reads the name as wanted.
    present = [p for p in dict.fromkeys(found.present) if p not in named_away]
    # The reader does not always put a negated company phrase, or "only", in `who` (#2061
    # round 3): either is as likely to land in `what`, or to be dropped from every span.
    # Negation and "only" are read over the whole request too, filling only what the spans
    # left empty. This must never turn an ordinary word elsewhere in the request into a
    # REQUIRED company (round 4): "my son's band concerts" has no negation or "only" at
    # all, and reading "band" as a required company there emptied its own pool. A required
    # company from the whole text is adopted only together with its own "only": negation
    # alone can still fill `absent`, since absence carries no such risk.
    company = found.company.required or (whole.required if whole.exclusive else None)
    exclusive = found.company.exclusive and found.company.required is not None
    anchors, only_whose, reasons = _owner_and_partner(request, found.english, household, lexicon)
    return WhoLink(
        present=tuple(present),
        absent_present=tuple(dict.fromkeys(found.absent)),
        anchors=tuple(p for p in dict.fromkeys(anchors + present) if p not in found.absent),
        # "My son" says whose son: the owner need not be in his pictures.
        only_whose=tuple(p for p in anchors if p not in present) if only_whose else (),
        company=company,
        absent_company=found.company.absent or whole.absent,
        company_only=exclusive or (whole.exclusive and company is not None),
        unplaced=tuple(dict.fromkeys(found.unplaced)),
        unproven=tuple(dict.fromkeys(found.unproven)),
        described=tuple(dict.fromkeys(found.described)),
        words=frozenset(found.words),
        reasons=tuple(reasons + found.reasons),
    )


def _owner_and_partner(
    request: str,
    english: Sequence[tuple[str, ...]],
    household: Household,
    lexicon: Lexicon,
) -> tuple[list[str], bool, list[Reason]]:
    """Whom the request's own "I" and "we" anchor, and whether they only say whose someone is."""
    words = tuple(words_of(request))
    if _FOREIGN_TOO.intersection(words) and _is_foreign(words, household.people, lexicon):
        words = tuple(word for word in words if word not in _FOREIGN_TOO)
    clauses = [words, *english]
    # "Without my son" says whose son, not that the owner is in it.
    said = {
        word
        for clause in clauses
        for before, word in pairwise(["", *clause])
        if not negation.is_negation(before)
    }
    anchors, reasons = _speakers(said, household, lexicon)
    return anchors, not any(_speaks(clause, lexicon) for clause in clauses), reasons


def _is_foreign(
    words: Sequence[str], people: Mapping[str, LibraryPerson], lexicon: Lexicon
) -> bool:
    names = {fold(word) for person in people.values() for word in words_of(person.name)}
    unknown = [word for word in unknown_words(" ".join(words), lexicon) if fold(word) not in names]
    return bool(unknown) and _ENGLISH_SIGNS.isdisjoint(words)


def _speaks(words: Sequence[str], lexicon: Lexicon) -> bool:
    """Whether the owner is one of those the words are about: "my son" only says whose son."""
    return any(
        word in FIRST_PERSON and not (word in _POSSESSIVES and lexicon.is_human(_bare(after)))
        for word, after in pairwise([*words, ""])
    )


def _speakers(
    said: set[str], household: Household, lexicon: Lexicon
) -> tuple[list[str], list[Reason]]:
    """The people "I" and "we" anchor: the owner, and the partner by role in the people file."""
    owner = household.owner
    anchors: list[str] = []
    reasons: list[Reason] = []
    first_person = sorted(said & FIRST_PERSON)
    if first_person and owner:
        anchors.append(owner.person_id)
        reasons.append(
            Reason(
                ", ".join(first_person),
                "first person: dates and homes only, no face needed (you usually hold the camera)",
                f"you ({owner.name})",
            )
        )
    if said & _WE:
        partners = [
            person
            for person in household.people.values()
            if person.role and lexicon.names_role(person.role, _PARTNER_ROLE)
        ]
        anchors += [person.person_id for person in partners]
        if partners:
            reasons.append(
                Reason(
                    ", ".join(sorted(said & _WE)),
                    "we: you and your partner, by the role in your people file",
                    ", ".join(person.name for person in partners),
                )
            )
    return anchors, reasons


def _with_its_negation(request: str, span: str) -> str:
    """The span with the negation markers the request says right before it (#2138).

    The reader picks "les enfants" out of "la plage sans les enfants" and leaves "sans"
    behind; read alone, the span would require the children the request asks away.
    """
    said = words_of(negation.elide(request))
    words = words_of(negation.elide(span))
    for start in range(len(said) - len(words) + 1):
        if words and said[start : start + len(words)] == words:
            before = start
            while before > 0 and negation.is_negation(said[before - 1]):
                before -= 1
            return " ".join(said[before : start + len(words)])
    return span


def _company_in_text(text: str, lexicon: Lexicon) -> _Company:
    """Company and negation read over a whole request, with no face-naming at stake: used
    only as a fallback for what the who spans missed (#2061)."""
    if negation.cjk_locale_of(text) is not None:
        negated, exclusive, kind = negation.cjk_company(text)
        if not kind:
            return _Company()
        return replace(_company_reason(text, kind, negated=negated)[0], exclusive=exclusive)
    company = _Company()
    for clause in negation.clauses(text):
        company = _company_of(clause, _tokens(clause.words), company, [])
    return company


class _Reader:
    """Reads the request's words for people, clause by clause, into who they mean."""

    def __init__(
        self,
        request: str,
        people: Mapping[str, LibraryPerson],
        lexicon: Lexicon,
        asker: Asker,
        elsewhere: frozenset[str],
    ) -> None:
        self._request = request
        self._people = people
        self._lexicon = lexicon
        self._asker = asker
        self._elsewhere = elsewhere
        self._names = {fold(word) for person in people.values() for word in words_of(person.name)}

    def read(self, span: str, found: _Found) -> None:
        """Who one who-span names, clause by clause, so a mixed request ("with the kids, no rain")
        never lets one clause's negation invert another's (#2061)."""
        if negation.cjk_locale_of(span) is not None:
            negated, exclusive, kind = negation.cjk_company(span)
            if kind:
                company, reason = _company_reason(span, kind, negated=negated)
                found.company = replace(company, exclusive=exclusive)
                found.reasons.append(reason)
                return
            clauses = [negation.Clause((span,), negated, exclusive)]
        else:
            clauses = [
                replace(clause, words=_with_in_laws(clause.words))
                for clause in negation.clauses(span)
            ]
        for clause in clauses:
            self._clause(clause, found)

    def _clause(self, clause: negation.Clause, found: _Found) -> None:
        spoken = clause
        if self._needs_english(clause.words, negated=clause.negated):
            spoken = self._in_english(clause, found)
        tokens = _tokens(spoken.words)
        before = len(found.present) + len(found.absent)
        company = found.company
        found.company = _company_of(
            spoken, tokens, company, found.reasons, skip=self._people_said(spoken, tokens, found)
        )
        nobody_new = len(found.present) + len(found.absent) == before
        if nobody_new and found.company == company:
            self._describe(spoken, tokens, found)
        else:
            found.words |= set(clause.words)

    def _needs_english(self, words: Sequence[str], *, negated: bool) -> bool:
        """Whether a clause's words must be put in English before they are matched.

        A clause of only names, company words and English words for people is read as it is.
        Another word asks, unless the clause is English on its face: a small word such as "mon"
        or "min" is in the dictionary too, so knowing every word proves nothing alone.
        """
        lexicon = self._lexicon
        tokens = _tokens(words)
        if any(negation.cjk_locale_of(token) for token in tokens):
            return True
        said = [t for t in tokens if not self._explained(t)]
        company = any(negation.request_kind_of(t, negated=True) for t in tokens)
        if not said or (negated and company):
            return False
        known = all(
            lexicon.noun_base(t) or lexicon.verb_base(t) or lexicon.is_adjective(t) for t in said
        )
        english = not _ENGLISH_SIGNS.isdisjoint(tokens) or any(
            lexicon.is_human(t) or caption_kind_of(t) or lexicon.noun_base(t) not in {None, t}
            for t in tokens
        )
        return not (known and english)

    def _explained(self, token: str) -> bool:
        if token in FIRST_PERSON | GLUE or not token[0].isalpha():
            return True
        if negation.is_article(token) or negation.is_conjunction(token):
            return True
        if (
            negation.is_skip_word(token)
            or fold(token) in self._names
            or len(token.rstrip("'’")) < 2
        ):
            return True
        if self._lexicon.is_human(token):
            return True
        kind = negation.request_kind_of(token, negated=True)
        # "Oma" is a word for people, and one person: the people file names her in English.
        return kind is not None and not negation.is_grandparent(token)

    def _in_english(self, clause: negation.Clause, found: _Found) -> negation.Clause:
        markers = [word for word in clause.words if negation.is_skip_word(word)]
        phrase = " ".join(word for word in clause.words if word not in markers)
        got = ask_again_if_cut(
            self._asker,
            question(_PEOPLE_IN_ENGLISH, {"owner_request": self._request, "phrase": phrase}),
            object_schema(english={"type": "string", "maxLength": _LONGEST_PHRASE}),
            max_tokens=120,
        )
        said = str(got.get("english") or "") if got else ""
        english = _TOKEN.findall(_IN_LAW.sub(r"\1-in-law", said.lower()))
        words = [word for word in english if not negation.is_skip_word(word)]
        if not words or words == [word for word in clause.words if word not in markers]:
            return clause
        rule = "the reader put the words for people in English, as the people file is"
        found.reasons.append(Reason(phrase, rule, " ".join(words)))
        if not clause.negated:
            found.english.append(tuple(words))
        if clause.negated and not markers:
            markers = ["without"]
        return replace(clause, words=(*markers, *words))

    def _people_said(
        self, clause: negation.Clause, tokens: Sequence[str], found: _Found
    ) -> frozenset[int]:
        """Record each person the clause names; the places of the words that need no company."""
        settled: set[int] = set()
        for index, token in enumerate(tokens):
            if token in FIRST_PERSON or negation.is_skip_word(token):
                continue
            negated = clause.negated_at(index) or negation.is_self_negating(token)
            named, rule, every = self._matches(tokens, index)
            if named:
                settled.add(index)
                self._record(named, rule, token, negated=negated, every=every, found=found)
            elif why := self._nobody(tokens, index):
                if negated or (token in self._elsewhere and "called" in why):
                    # Asked away, its word still leaves out the captions that say it; filed
                    # under another part too, a name is looked for there.
                    found.unproven.append(why)
                    continue
                settled.add(index)
                found.unplaced.append(why)
                rule = "someone in particular, and nobody in your people file fits"
                found.reasons.append(Reason(token, rule, why))
        return frozenset(settled)

    def _matches(self, tokens: Sequence[str], index: int) -> tuple[list[LibraryPerson], str, bool]:
        """The people a word names, the rule, and whether the word means every one of them."""
        token = tokens[index]
        people = list(self._people.values())
        if named := _named(" ".join(tokens[index : index + 2]), token, people):
            return named, "a name in your people file", False
        names_role = self._lexicon.names_role
        base = self._lexicon.noun_base(token) or token
        kind = negation.request_kind_of(token)
        plural = base != token
        # A plural the word tables know asks for company ("the kids"), and so does a group ("the
        # family"), whoever has that word as a role; "my sisters" is every one of them.
        if kind and (plural or self._lexicon.is_group(base)):
            return [], "", False
        roles = [p for p in people if p.role and names_role(base, p.role)]
        if not roles and not kind and (plural or self._ours(tokens, index)):
            # "My parents" are the mother and the father: the role is a kind of the word.
            roles = [p for p in people if p.role and names_role(p.role, base)]
        return roles, "a role in your people file", plural

    def _nobody(self, tokens: Sequence[str], index: int) -> str:
        """Why a word for someone in particular finds nobody, or "" when it means no such one."""
        token = tokens[index]
        if self._explained_away(token):
            return ""
        lexicon = self._lexicon
        base = lexicon.noun_base(token) or token
        everyone = any(negation.is_everyone(other) for other in tokens)
        kind = negation.request_kind_of(token, negated=True)
        if kind and (everyone or not negation.is_grandparent(token)):
            return ""
        if lexicon.is_relative(base) or (self._ours(tokens, index) and lexicon.is_adult(base)):
            return f"nobody in your people has the role {base}"
        if lexicon.is_common_word(base) or lexicon.is_adjective(token) or lexicon.verb_base(token):
            return ""
        return f"nobody in your people is called {_as_written(self._request, token)}"

    def _explained_away(self, token: str) -> bool:
        return (
            not token.replace("-", "").isalpha()
            or token in GLUE
            or fold(token) in self._names
            or negation.is_article(token)
        )

    def _ours(self, tokens: Sequence[str], index: int) -> bool:
        """Whether the word is the owner's someone: "my neighbour", "our old teacher"."""
        for before in reversed(tokens[:index]):
            if before in _POSSESSIVES:
                return True
            if not self._lexicon.is_adjective(before):
                return False
        return False

    def _describe(self, clause: negation.Clause, tokens: Sequence[str], found: _Found) -> None:
        # "The cyclists", "a fisherman": nobody in particular, so a caption has to say so.
        # Read only when the clause gave nothing else.
        if clause.negated or found.unplaced:
            return
        for token in tokens:
            if self._explained_away(token) or not self._lexicon.is_human(token):
                continue
            word = self._lexicon.noun_base(token) or token
            found.described.append(word)
            rule = "a word for people that names no one of yours"
            found.reasons.append(Reason(token, rule, f"a caption has to name {word}"))

    def _record(
        self,
        named: list[LibraryPerson],
        rule: str,
        token: str,
        *,
        negated: bool,
        every: bool,
        found: _Found,
    ) -> None:
        if len(named) > 1 and not every:
            picked, votes = _which(self._request, named, self._asker)
            rule += f"; {len(named)} fit, the model picked {picked.name} ({tally(votes)})"
            named = [picked]
        ids = [person.person_id for person in named]
        names = ", ".join(person.name for person in named)
        if negated:
            found.absent.extend(ids)
            rule += ": negated, excluded by their own face"
        else:
            found.present.extend(ids)
            rule += ": recognised faces required, on the picture itself"
        found.reasons.append(Reason(token, rule, names))

    def named_away(self) -> tuple[list[str], list[Reason]]:
        """The people the request names right after a negation, wherever the reader filed them.

        "Our wedding without Bo" can land whole under what the photos show, where no one looks
        for a name. A list goes on ("without Bo and Di"); a comma or another word ends it.
        """
        found = _Found()
        text = _IN_LAW.sub(r"\1-in-law", negation.elide(self._request))
        tokens = [_bare(token) for token in _REQUEST_TOKEN.findall(text)]
        for start, end in _negated_runs(tokens):
            for named, rule, token, every in self._names_from(tokens[start:end]):
                if not any(person.person_id in found.absent for person in named):
                    self._record(named, rule, token, negated=True, every=every, found=found)
        return found.absent, found.reasons

    def _names_from(self, said: Sequence[str]) -> list[tuple[list[LibraryPerson], str, str, bool]]:
        """The people a negated stretch names from its start, each with the rule and the word."""
        found: list[tuple[list[LibraryPerson], str, str, bool]] = []
        others = 0
        lowered = [token.lower() for token in said]
        for index, token in enumerate(said):
            named, rule, every = self._matches(lowered, index)
            # A name that is also a word ("rose") is a name only when written as one.
            common = token.islower() and self._lexicon.is_common_word(token)
            if named and not (common and "name" in rule):
                found.append((named, rule, token, every))
                others = 0
            elif not (found and negation.lists_on(token)):
                others += 1
            if others > _WORDS_BEFORE_A_NAME:
                break
        return found


def _negated_runs(tokens: Sequence[str]) -> list[tuple[int, int]]:
    """Each stretch of words a negation covers, up to a comma, a full stop or the next negation.

    Two negations in a row cancel ("not without Bo"), and "not only" asks nothing away.
    """
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, token in enumerate([*tokens, "."]):
        marker = negation.is_negation(token)
        if not (marker or not token[0].isalnum() or negation.is_exclusive(token)):
            continue
        cancelled = marker and start == index
        if start is not None and start < index:
            runs.append((start, index))
        start = index + 1 if marker and not cancelled else None
    return runs


def _with_in_laws(words: Sequence[str]) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(_IN_LAW.sub(r"\1-in-law", " ".join(words))))


def _bare(token: str) -> str:
    return token.removesuffix("'s").removesuffix("’s")


def _tokens(words: Sequence[str]) -> list[str]:
    return [_bare(word) for word in words]


def _as_written(request: str, word: str) -> str:
    return next((w for w in _TOKEN.findall(request) if _bare(w).lower() == word), word)


def _company_of(
    clause: negation.Clause,
    tokens: Sequence[str],
    company: _Company,
    reasons: list[Reason],
    *,
    skip: Collection[int] = (),
) -> _Company:
    """The company a clause's words ask for, or ask away; `skip` are the words that name someone."""
    for index, token in enumerate(tokens):
        if index in skip or token in FIRST_PERSON or negation.is_skip_word(token):
            continue
        # Negation scopes forward from where it is said, not back over the words already
        # read ("kids not wearing hats" keeps the kids: "not" negates "wearing hats", said
        # after "kids", never the company word that came before it) (#2061).
        negated_here = clause.negated_at(index) or negation.is_self_negating(token)
        kind = negation.request_kind_of(token, negated=negated_here)
        if _carves_out_of_everyone(token, kind, negated_here, tokens):
            reasons.append(_no_one_to_carve_out(token))
            continue
        # Required and absent are independent slots: each word's own negation decides which
        # one it fills, so an earlier word filling one never blocks the other (#2061).
        slot_free = company.absent is None if negated_here else company.required is None
        if kind and slot_free:
            filled, reason = _company_reason(token, kind, negated=negated_here)
            company = replace(
                company,
                required=filled.required or company.required,
                absent=filled.absent or company.absent,
            )
            reasons.append(reason)
    return replace(company, exclusive=company.exclusive or clause.exclusive)


def _carves_out_of_everyone(
    token: str, kind: str | None, negated: bool, tokens: Sequence[str]
) -> bool:
    """A relation said against "everyone" ("everyone except grandpa") is one person, not no
    people: the people file did not name them, so it must not turn into an absence of
    everyone that cancels the required company (#2072)."""
    return (
        negated
        and kind == "people"
        and negation.is_specific_relation(token)
        and any(negation.is_everyone(other) for other in tokens)
    )


def _no_one_to_carve_out(token: str) -> Reason:
    return Reason(
        token,
        "a relation said against everyone, and no one in your people file has that role",
        "no one excluded",
    )


def _company_reason(token: str, kind: str, *, negated: bool) -> tuple[_Company, Reason]:
    if negated:
        reason = Reason(
            token,
            f"negated: a word for {kind}, asked away",
            f"{kind} must be ABSENT from the photos",
        )
        return _Company(absent=kind), reason
    reason = Reason(
        token,
        f"a plural word for {kind}; a caption naming {kind} shows it",
        f"{kind} must be in the photos, no one in particular",
    )
    return _Company(required=kind), reason


def _named(pair: str, token: str, people: Sequence[LibraryPerson]) -> list[LibraryPerson]:
    full = [person for person in people if fold(person.name) == fold(pair)]
    if full:
        return full
    return [
        person
        for person in people
        if person.name.split() and fold(person.name.split()[0]) == fold(token)
    ]


def _which(
    request: str, candidates: Sequence[LibraryPerson], asker: Asker
) -> tuple[LibraryPerson, Counter[str]]:
    labels = {
        f"{person.name} ({person.role})" if person.role else person.name: person
        for person in candidates
    }
    picked, votes = choose(asker, _WHICH_PERSON, {"owner_request": request}, list(labels))
    return labels[picked], Counter({labels[label].name: n for label, n in votes.items()})
