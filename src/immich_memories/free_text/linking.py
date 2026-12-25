"""Linking a reading to the library, by code: who, when and where the request means.

The model read the request into spans; nothing here lets it decide what a span means when
grammar, the people file, WordNet or arithmetic can. It is asked only to pick between
options code built (which of two people a first name means, which place a phrase says, an
age read as numbers), and every decision keeps its reason for the trace.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import pairwise

from immich_memories.free_text import negation
from immich_memories.free_text.calendar import (
    ANY_TIME,
    PARTICULAR,
    meaning_of_undated,
    months_said,
    named_span,
)
from immich_memories.free_text.homes import Home
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson
from immich_memories.free_text.reading import (
    Asker,
    Reading,
    ask_again_if_cut,
    choose,
    object_schema,
    question,
    three_orders,
    words_of,
)

# The owner's own words for themself. The library is the owner's point of view: "I" and "me"
# usually stand behind the camera, so they anchor facts (an age, a home), never a face.
FIRST_PERSON = frozenset(
    {"i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"}
)
# "We" is the owner and their partner: "our wedding" is the two of them.
_WE = frozenset({"we", "us", "our", "ours", "ourselves"})
_PARTNER_ROLE = "partner"

_AGE = """The request says when its photos were taken (time_words). Does it give that time as a
person's age (is_age)? Then give the youngest and the oldest age it means and whose age it is.
Reason first. Return JSON."""
_DATES = """Give the date range the photos were taken in (YYYY-MM-DD, or null for no bound). Use the
facts given: people's birth dates, when the owner moved into each home, years written in the
request, today's date. A request that runs on ("since", "along the years") leaves the end open.
Return JSON."""
_SAID_BY_OWNER = "the owner, who says I, me, my, we, our"
# Years written in the request are pattern work: four digits from 1800 to 2099.
_YEAR = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_ISO_DATE = {"type": ["string", "null"], "pattern": "^[12][0-9]{3}-[01][0-9]-[0-3][0-9]$"}

# The prepositions a trailing time phrase starts with: "along the years", "over the summers".
_TIME_PREPOSITIONS = frozenset(
    {"along", "over", "through", "across", "during", "throughout", "since", "in", "for"}
)

_WHERE_OF = """The request says where its photos were taken (where_the_request_says). Which of these
places does that mean? Pick one. Reason first. Return JSON."""
# Words that carry no place of their own: once the subject's nouns are gone, a phrase of only
# these ("at the", "and") says nowhere.
_ARTICLES = frozenset(
    {"a", "an", "the", "some", "and", "or", "my", "our", "his", "her", "their", "its", "your"}
)
GLUE = _ARTICLES | frozenset({"at", "in", "on", "to", "from", "of", "by", "with", "near", "around"})
# The words a prepositional phrase starts with: the noun before one heads it ("the skyline from
# the bridge" shows a skyline).
PREPOSITIONS = (GLUE - _ARTICLES) | _TIME_PREPOSITIONS
# Nested scopes, narrowest first: several phrases give the widest one.
_NESTED = ("home", "home_at_time", "near_home", "anywhere")

FILTERS_NOTHING = "any time: these words filter nothing"

_WHICH_PERSON = "Which of these people does the owner's request mean? Pick one. Return JSON."


@dataclass(frozen=True)
class Reason:
    """One decision: the request's words it read, the rule or question, what came out."""

    said: str
    rule: str
    outcome: str

    def line(self) -> str:
        """The decision as the trace prints it."""
        words = f'your words "{self.said}"' if self.said else "nothing said"
        return f"{words} -> {self.outcome} ({self.rule})"


@dataclass(frozen=True)
class Household:
    """What the library knows of the owner's household: the people file and the homes."""

    people: Mapping[str, LibraryPerson]
    owner_id: str | None = None
    homes: tuple[Home, ...] = ()
    # Which months a season name means: "north" or "south".
    hemisphere: str = "north"

    @property
    def owner(self) -> LibraryPerson | None:
        """The owner's people-file entry, when the owner is identified."""
        return self.people.get(self.owner_id) if self.owner_id else None


@dataclass(frozen=True)
class WhoLink:
    """Who the request is about."""

    # People-file persons whose face must be recognised on the photo itself (#1954).
    present: tuple[str, ...] = ()
    # A named or role-matched person a negated clause excluded ("without Cy"): their face
    # must be ABSENT, never required (#2061).
    absent_present: tuple[str, ...] = ()
    # Persons whose facts date or place the request: the owner for "I", the partner for
    # "we", and everyone present.
    anchors: tuple[str, ...] = ()
    # "children", "teens", "people" or "performers": a plural word for people asks for
    # company, no one in particular.
    company: str | None = None
    # The request asks this company be ABSENT from the photos ("no humans", "sans enfants"):
    # never required, the opposite (#2061).
    absent_company: str | None = None
    # "only the performers": `company` is required and excludes anyone else of that kind.
    company_only: bool = False
    reasons: tuple[Reason, ...] = ()

    @property
    def leaves_out(self) -> bool:
        """Whether the request asks anyone away, by name or by kind."""
        return bool(self.absent_present or self.absent_company)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def link_who(
    request: str,
    who: Sequence[str],
    household: Household,
    lexicon: Lexicon,
    asker: Asker,
) -> WhoLink:
    """The people a request names, by grammar and the people file, never by the model's guess.

    First-person words anywhere in the request ("our wedding" reads as a what) are the owner,
    and "we" adds the partner by role. In the who spans, a name or a people-file role
    requires that person's face; a curated word for people asks for company ("children",
    "teens", "performers"), per supported locale. Negation on a clause of its own
    ("no humans", "sans les enfants") turns a required name or company into an absent one,
    never the other way; a double negation ("not without the kids") cancels back to
    required (#2061). The model only picks between people one word fits.
    """
    people = household.people
    words = words_of(request)
    # "Without my son" says whose son, not that the owner is in it.
    said = {word for before, word in pairwise(["", *words]) if not negation.is_negation(before)}
    anchors, reasons = _speakers(said, household, lexicon)
    present: list[str] = []
    absent_present: list[str] = []
    company: str | None = None
    absent_company: str | None = None
    company_only = False
    for span in who:
        found, span_absent, span_company, span_reasons = _people_in(
            request, _with_its_negation(request, span), people, lexicon, asker
        )
        present += found
        absent_present += span_absent
        company = company or span_company.required
        absent_company = absent_company or span_company.absent
        company_only = company_only or (
            span_company.exclusive and span_company.required is not None
        )
        reasons += span_reasons
    present = list(dict.fromkeys(present))
    # The reader does not always put a negated company phrase, or "only", in `who` (#2061
    # round 3): either is as likely to land in `what`, or to be dropped from every span.
    # Negation and "only" are read over the whole request too, filling only what the spans
    # left empty. This must never turn an ordinary word elsewhere in the request into a
    # REQUIRED company (round 4): "my son's band concerts" has no negation or "only" at
    # all, and reading "band" as a required company there emptied its own pool. A required
    # company from the whole text is adopted only together with its own "only": negation
    # alone can still fill `absent`, since absence carries no such risk.
    whole = _company_in_text(request, lexicon)
    if whole.exclusive:
        company = company or whole.required
    absent_company = absent_company or whole.absent
    named_away, away_reasons = _named_away(request, people, lexicon, asker)
    if not set(named_away) <= set(absent_present):
        reasons += away_reasons
    absent_present += named_away
    # Asked away wins: a span the reader cut short of its negation reads the name as wanted.
    present = [person for person in present if person not in named_away]
    company_only = company_only or (whole.exclusive and company is not None)
    return WhoLink(
        present=tuple(present),
        absent_present=tuple(dict.fromkeys(absent_present)),
        anchors=tuple(p for p in dict.fromkeys(anchors + present) if p not in absent_present),
        company=company,
        absent_company=absent_company,
        company_only=company_only,
        reasons=tuple(reasons),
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


def _company_in_text(text: str, lexicon: Lexicon) -> _SpanCompany:
    """Company and negation read over a whole request, with no face-naming at stake: used
    only as a fallback for what the who spans missed (#2061). Reuses `_scan_clause` with no
    people to name, so a name anywhere in the request can never be matched by this pass."""
    if negation.cjk_locale_of(text) is not None:
        negated, exclusive, kind = negation.cjk_company(text)
        if not kind:
            return _SpanCompany()
        return replace(_company_reason(text, kind, negated=negated)[0], exclusive=exclusive)
    company = _SpanCompany()
    for clause in negation.clauses(text):
        company = _scan_clause(clause, text, {}, lexicon, _NO_ASKER, [], [], [], company)
    return company


_REQUEST_TOKEN = re.compile(r"[\w'’]+|[,;.!?]")
# How many words may stand between a negation and the name it asks away ("ohne meinen Bo"): past
# that the name belongs to something else ("no cars at Bo's wedding").
_WORDS_BEFORE_A_NAME = 1


def _named_away(
    request: str, people: Mapping[str, LibraryPerson], lexicon: Lexicon, asker: Asker
) -> tuple[list[str], list[Reason]]:
    """The people the request names right after a negation, wherever the reader filed them.

    "Our wedding without Bo" can land whole under what the photos show, where no one looks for
    a name. A list goes on ("without Bo and Di"); a comma or another word ends it.
    """
    absent: list[str] = []
    reasons: list[Reason] = []
    tokens = [
        token.removesuffix("'s").removesuffix("’s")
        for token in _REQUEST_TOKEN.findall(negation.elide(request))
    ]
    for start, end in _negated_runs(tokens):
        for named, rule, token in _names_from(tokens, start, end, people, lexicon):
            if not any(person.person_id in absent for person in named):
                _record_named(request, named, rule, token, True, [], absent, reasons, asker)
    return absent, reasons


def _names_from(
    tokens: Sequence[str],
    start: int,
    end: int,
    people: Mapping[str, LibraryPerson],
    lexicon: Lexicon,
) -> list[tuple[list[LibraryPerson], str, str]]:
    """The people a negated stretch names from its start, each with the rule and the word said."""
    found: list[tuple[list[LibraryPerson], str, str]] = []
    others = 0
    for index in range(start, end):
        token = tokens[index]
        named, rule = _matches(" ".join(tokens[index : index + 2]), token.lower(), people, lexicon)
        # A name that is also a word ("rose") is a name only when written as one.
        if named and not (token.islower() and lexicon.is_common_word(token) and "name" in rule):
            found.append((named, rule, token))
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


class _NoAsker:
    """Never reached: `_scan_clause` only asks when a name matched two or more people,
    which an empty people mapping can never do."""

    def ask(self, prompt: str, schema: Mapping[str, object], *, max_tokens: int) -> None:
        raise AssertionError("the whole-text company fallback names nobody to ask about")


_NO_ASKER = _NoAsker()


@dataclass(frozen=True)
class _SpanCompany:
    """What one who-span said about company, no one in particular."""

    required: str | None = None
    absent: str | None = None
    exclusive: bool = False


def _people_in(
    request: str,
    span: str,
    people: Mapping[str, LibraryPerson],
    lexicon: Lexicon,
    asker: Asker,
) -> tuple[list[str], list[str], _SpanCompany, list[Reason]]:
    """Who one who-span names, clause by clause, so a mixed request ("with the kids, no rain")
    never lets one clause's negation invert another's (#2061)."""
    found: list[str] = []
    absent: list[str] = []
    company = _SpanCompany()
    reasons: list[Reason] = []
    if negation.cjk_locale_of(span) is not None:
        negated, exclusive, kind = negation.cjk_company(span)
        if kind:
            company, reason = _company_reason(span, kind, negated=negated)
            company = replace(company, exclusive=exclusive)
            reasons.append(reason)
        return found, absent, company, reasons
    for clause in negation.clauses(span):
        company = _scan_clause(
            clause, request, people, lexicon, asker, found, absent, reasons, company
        )
    return found, absent, company, reasons


def _scan_clause(
    clause: negation.Clause,
    request: str,
    people: Mapping[str, LibraryPerson],
    lexicon: Lexicon,
    asker: Asker,
    found: list[str],
    absent: list[str],
    reasons: list[Reason],
    company: _SpanCompany,
) -> _SpanCompany:
    tokens = [token.removesuffix("'s").removesuffix("’s") for token in clause.words]
    for index, token in enumerate(tokens):
        if token in FIRST_PERSON or negation.is_skip_word(token):
            continue
        # Negation scopes forward from where it is said, not back over the words already
        # read ("kids not wearing hats" keeps the kids: "not" negates "wearing hats", said
        # after "kids", never the company word that came before it) (#2061).
        negated_here = clause.negated_at(index) or negation.is_self_negating(token)
        named, rule = _matches(" ".join(tokens[index : index + 2]), token, people, lexicon)
        if named:
            _record_named(request, named, rule, token, negated_here, found, absent, reasons, asker)
            continue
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


def _record_named(
    request: str,
    named: list[LibraryPerson],
    rule: str,
    token: str,
    negated: bool,
    found: list[str],
    absent: list[str],
    reasons: list[Reason],
    asker: Asker,
) -> None:
    if len(named) > 1:
        picked, votes = _which(request, named, asker)
        rule += f"; {len(named)} fit, the model picked {picked.name} ({_tally(votes)})"
        named = [picked]
    ids = [person.person_id for person in named]
    names = ", ".join(person.name for person in named)
    if negated:
        absent.extend(ids)
        reasons.append(Reason(token, f"{rule}: negated, excluded by their own face", names))
    else:
        found.extend(ids)
        reasons.append(
            Reason(token, f"{rule}: recognised faces required, on the picture itself", names)
        )


def _company_reason(token: str, kind: str, *, negated: bool) -> tuple[_SpanCompany, Reason]:
    if negated:
        reason = Reason(
            token,
            f"negated: a word for {kind}, asked away",
            f"{kind} must be ABSENT from the photos",
        )
        return _SpanCompany(absent=kind), reason
    reason = Reason(
        token,
        f"a plural word for {kind}; a caption naming {kind} shows it",
        f"{kind} must be in the photos, no one in particular",
    )
    return _SpanCompany(required=kind), reason


def _matches(
    pair: str, token: str, people: Mapping[str, LibraryPerson], lexicon: Lexicon
) -> tuple[list[LibraryPerson], str]:
    named = _named(pair, token, people)
    if named:
        return named, "a name in your people file"
    # Only a singular noun names a role: a plural of people asks for company instead.
    if lexicon.noun_base(token) != token:
        return [], ""
    roles = [p for p in people.values() if p.role and lexicon.names_role(token, p.role)]
    return roles, "a role in your people file"


def _named(pair: str, token: str, people: Mapping[str, LibraryPerson]) -> list[LibraryPerson]:
    full = [person for person in people.values() if _fold(person.name) == _fold(pair)]
    if full:
        return full
    return [
        person
        for person in people.values()
        if person.name.split() and _fold(person.name.split()[0]) == _fold(token)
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


def _tally(votes: Counter[str]) -> str:
    if not votes:
        return "no majority: the first option"
    return ", ".join(f"{option} {count}/3" for option, count in votes.most_common())


@dataclass(frozen=True)
class WhenLink:
    """The days the request's photos were taken in; None is no bound."""

    start: date | None = None
    end: date | None = None
    reasons: tuple[Reason, ...] = ()
    # "The lake in summer": only these months, of every year inside the bounds; () is all.
    months: tuple[int, ...] = ()
    # Time words that mean a particular time nothing could date: no film can answer them.
    unread: str = ""

    @property
    def dated(self) -> bool:
        """Whether the request's time words set any date filter."""
        return bool(self.start or self.end or self.months)

    def holds(self, day: date) -> bool:
        """Whether a picture taken that day is inside the request's dates."""
        return (
            (self.start is None or day >= self.start)
            and (self.end is None or day <= self.end)
            and (not self.months or day.month in self.months)
        )

    def said(self) -> str:
        """The dates as the trace and the report print them."""
        bounds = f"{self.start or 'any time'} to {self.end or 'open'}"
        if not self.months:
            return bounds
        months = months_said(self.months)
        return f"{months}, {bounds}" if self.start or self.end else f"{months} of every year"


def link_when(
    request: str,
    when: Sequence[str],
    who: WhoLink,
    household: Household,
    asker: Asker,
    *,
    today: date,
) -> WhenLink:
    """The request's dates: an age or a season read by the model with the calendar in code, or
    the model dating the request from the facts given; nothing said, nothing asked.

    The model wrote two years for a decade when it did the calendar itself, so it only reads
    the age ("in our 20s": 20 to 29, the owner's) and code adds it to the birth date. The
    dates question runs only when the request has time words, written years or people
    present; a request that says none of these is any time.
    """
    said = " | ".join(when)
    anchors = [household.people[p] for p in who.anchors if p in household.people]
    age = _age(request, when, anchors, household.owner_id, asker)
    if age is not None:
        name, born, youngest, oldest, votes = age
        first = _birthday(born, youngest)
        last = _birthday(born, oldest + 1) - timedelta(days=1)
        rule = (
            f"the model read an age: {youngest} to {oldest}, {name}'s ({votes}); "
            f"code: born {born.isoformat()}"
        )
        return WhenLink(first, last, (Reason(said, rule, f"{first} to {last}"),))
    years = sorted(set(_YEAR.findall(request)))
    if not (when or years or who.present):
        return WhenLink(reasons=(Reason("", "no time words, years or people to date", "any time"),))

    def ask_dates() -> tuple[date | None, date | None]:
        return _dates(request, when, years, anchors, household, asker, today)

    # Asked even of a lone year: the reading may leave "autumn" of "autumn 2021" to the subject.
    if when:
        span = named_span(
            request,
            when,
            [int(year) for year in years],
            asker,
            today=today,
            hemisphere=household.hemisphere,
            year_of=lambda: [start.year] if (start := ask_dates()[0]) else [],
        )
        if span is not None:
            dated = WhenLink(span.start, span.end, months=span.months)
            return replace(dated, reasons=(Reason(said, span.rule, dated.said()),))
    start, end = ask_dates()
    rule = "the model dated it from the facts given (births, moving-in dates, years you wrote)"
    outcome = f"{start or 'any time'} to {end or 'open'}"
    return WhenLink(start, end, (Reason(said, rule, outcome),))


def settle_undated(when: WhenLink, reading: Reading, asker: Asker) -> WhenLink:
    """What becomes of time words that gave no dates: never dropped without a word.

    Words the subject also holds ("our wedding", "foggy days") are looked for there. The others
    are asked about: "along the years" is any time and "at dusk" is a look, both filmed from any
    time and said so; a particular time nobody could date is `unread`, and makes no film.
    """
    if when.dated:
        return when
    shown = {word for span in reading.what for word in words_of(span)}
    words = [span for span in reading.when if not set(words_of(span)) <= shown]
    if not reading.when:
        # A year on the page with no dates is as unread as any other time words.
        words = sorted(set(_YEAR.findall(reading.request)))
        if words:
            return _unread(when, " | ".join(words), "a year the model gave no dates for")
    if not words:
        return when
    said = " | ".join(words)
    meaning, votes = meaning_of_undated(reading.request, words, asker)
    rule = f"no dates; the model read them as {meaning.split(':')[0]} ({votes}/3)"
    if meaning == PARTICULAR:
        return _unread(when, said, rule)
    outcome = "any time" if meaning == ANY_TIME else FILTERS_NOTHING
    return replace(when, reasons=(*when.reasons, Reason(said, rule, outcome)))


def _unread(when: WhenLink, said: str, rule: str) -> WhenLink:
    reason = Reason(said, rule, "not understood, so no film")
    return replace(when, unread=said, reasons=(*when.reasons, reason))


def _age(
    request: str,
    when: Sequence[str],
    anchors: Sequence[LibraryPerson],
    owner_id: str | None,
    asker: Asker,
) -> tuple[str, date, int, int, str] | None:
    dated = {person.name: person for person in anchors if person.birth_date}
    born = {name: person.birth_date for name, person in dated.items() if person.birth_date}
    if not when or not dated:
        return None
    orders = list(dict.fromkeys(tuple(order) for order in three_orders(list(dated))))
    votes: Counter[tuple[str, int, int]] = Counter()
    for order in orders:
        people = [
            {
                "name": name,
                "born": str(dated[name].birth_date),
                "who": _SAID_BY_OWNER if dated[name].person_id == owner_id else "",
            }
            for name in order
        ]
        got = ask_again_if_cut(
            asker,
            question(_AGE, {"owner_request": request, "time_words": list(when), "people": people}),
            object_schema(
                reason={"type": "string", "maxLength": 200},
                is_age={"type": "boolean"},
                whose_age={"type": "string", "enum": list(order)},
                age_from={"type": "integer", "minimum": 0, "maximum": 120},
                age_to={"type": "integer", "minimum": 0, "maximum": 120},
            ),
            max_tokens=300,
        )
        # A yes/no gate, then plain numbers: offered a null, the model answered null after
        # reasoning "yes".
        if got is None or got.get("is_age") is not True or got.get("whose_age") not in dated:
            continue
        youngest = got.get("age_from")
        if not isinstance(youngest, int):
            continue
        oldest = got.get("age_to")
        oldest = max(oldest, youngest) if isinstance(oldest, int) else youngest
        votes[(got["whose_age"], youngest, oldest)] += 1
    best = votes.most_common(1)
    # A majority of the distinct asks: one person means one ask, and its answer stands.
    if not best or best[0][1] < min(2, len(orders)):
        return None
    (name, youngest, oldest), count = best[0]
    return name, born[name], youngest, oldest, f"{count}/{len(orders)}"


def _birthday(born: date, age: int) -> date:
    try:
        return born.replace(year=born.year + age)
    except ValueError:
        # Born on 29 February: the birthday in a common year is 28 February.
        return born.replace(year=born.year + age, day=28)


def _dates(
    request: str,
    when: Sequence[str],
    years: Sequence[str],
    anchors: Sequence[LibraryPerson],
    household: Household,
    asker: Asker,
    today: date,
) -> tuple[date | None, date | None]:
    facts = {
        "owner_request": request,
        "what_the_request_says_about_time": list(when),
        "today": today.isoformat(),
        "years_in_request": list(years),
        "people": [
            {"name": person.name, "born": str(person.birth_date or "unknown")} for person in anchors
        ],
        "homes": [
            {
                "moved_in": str(home.since or "before the library"),
                "moved_out": str(home.until or ""),
            }
            for home in household.homes
        ],
    }
    got = ask_again_if_cut(
        asker,
        question(_DATES, facts),
        object_schema(date_from=_ISO_DATE, date_to=_ISO_DATE),
        max_tokens=300,
    )
    if got is None:
        raise ValueError("Could not read the requested date bounds; please try again.")
    return _day(got.get("date_from")), _day(got.get("date_to"))


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def time_cut(phrase: str, lexicon: Lexicon) -> str:
    """The phrase without a trailing time phrase: from the last preposition whose words end on
    a period of time (WordNet's time_period, not a list). "closed eyes along the years" is
    "closed eyes"; the years are when, not what the photos show.
    """
    tokens = phrase.split()
    if len(tokens) < 2 or not lexicon.is_time_period(tokens[-1]):
        return phrase
    for index in range(len(tokens) - 2, -1, -1):
        if tokens[index].lower() in _TIME_PREPOSITIONS:
            return " ".join(tokens[:index])
    return phrase


@dataclass(frozen=True)
class WhereLink:
    """Where the request's photos were taken.

    `scope` is "anywhere", "home_at_time" (wherever the owner lived when the photo was taken),
    "near_home" (around that home), "home" (one particular home: `home`) or "trips" (away
    from home, on trips).
    """

    scope: str = "anywhere"
    home: Home | None = None
    reasons: tuple[Reason, ...] = ()


def _place_options(homes: Sequence[Home]) -> dict[str, tuple[str, Home | None]]:
    # Each option says what it means, as a semantic layer describes its fields: the model
    # picks by meaning, not by a label.
    options: dict[str, tuple[str, Home | None]] = {
        "anywhere: the request does not tie the photos to a place": ("anywhere", None)
    }
    if homes:
        options[
            "at home, wherever the owner lived when the photo was taken: what belongs to the "
            "owner's household and moves with them (their pets, life at home)"
        ] = ("home_at_time", None)
        options[
            "near home: around where the owner lived at the time, the neighbourhood and town, "
            "not only the house"
        ] = ("near_home", None)
    for home in homes:
        since = str(home.since.year) if home.since else "the start"
        until = str(home.until.year) if home.until else "now"
        options[
            f"at the home lived in from {since} to {until} only: that house or flat itself, "
            "or what happened in it"
        ] = ("home", home)
    options["away from home: only when the request says holidays, trips or travel"] = (
        "trips",
        None,
    )
    return options


def link_where(
    request: str,
    where: Sequence[str],
    subject_heads: Collection[str],
    household: Household,
    asker: Asker,
    *,
    whose: Sequence[str] = (),
) -> WhereLink:
    """Where the request's photos were taken: one voted place per phrase, several combined.

    A phrase counts only by its words beyond the subject's own nouns ("beaches and pools"
    says no place: the beaches are the subject). Each remaining phrase is one choice between
    the places code built from the homes, voted three times; several phrases are their union,
    so nested places give the widest and home with away gives anywhere. Nothing said is
    anywhere, asked of no one. `whose` are phrases asked whole because they say whose place it
    is ("in our garden").
    """
    said = " | ".join(where or whose)
    heads = {head.lower() for head in subject_heads}
    phrases = [phrase for span in where if (phrase := _beyond_subject(span, heads))]
    phrases = list(dict.fromkeys((*phrases, *whose)))
    if not phrases:
        rule = "nothing beyond the subject's own nouns" if where else "no place words"
        return WhereLink(reasons=(Reason(said, rule, "anywhere"),))
    options = _place_options(household.homes)
    picks = [
        choose(
            asker,
            _WHERE_OF,
            {"owner_request": request, "where_the_request_says": phrase},
            list(options),
        )
        for phrase in phrases
    ]
    chosen = [options[option] for option, _ in picks]
    scope, home = _union(chosen)
    asked = "; ".join(
        f'"{phrase}": {option.split(":")[0]} ({_tally(votes)})'
        for phrase, (option, votes) in zip(phrases, picks, strict=True)
    )
    return WhereLink(scope, home, (Reason(said, f"the model picked, per phrase: {asked}", scope),))


def _beyond_subject(span: str, heads: Collection[str]) -> str:
    words = [word for word in words_of(span) if word not in heads and word not in _ARTICLES]
    return " ".join(words) if any(word not in GLUE for word in words) else ""


def _union(chosen: Sequence[tuple[str, Home | None]]) -> tuple[str, Home | None]:
    scopes = {scope for scope, _ in chosen}
    if len(set(chosen)) == 1:
        return chosen[0]
    if "trips" in scopes or "anywhere" in scopes:
        return "anywhere", None
    widest = max(scopes, key=_NESTED.index)
    # Two particular homes are wider than either: the home of each photo's time.
    return ("home_at_time", None) if widest == "home" else (widest, None)
