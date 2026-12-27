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

from immich_memories.free_text.calendar import (
    ANY_TIME,
    PARTICULAR,
    YearlyDays,
    meaning_of_undated,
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
    # The anchors a possessive only names ("my son" says whose son): not in the pictures.
    only_whose: tuple[str, ...] = ()
    # Why each someone the request names was found nobody ("nobody in your people has the
    # role daughter"). Never dropped: the film would be of anyone.
    unplaced: tuple[str, ...] = ()
    # The same for someone asked away: only a caption's words can leave them out.
    unproven: tuple[str, ...] = ()
    # Words for people who are no one of the owner's ("cyclists"): a caption must name them.
    described: tuple[str, ...] = ()
    # The request's own words that say who, wanted or asked away.
    words: frozenset[str] = frozenset()
    reasons: tuple[Reason, ...] = ()

    @property
    def nobody(self) -> bool:
        """Whether the request is about someone and none of them is known."""
        return bool(self.unplaced) and not self.present

    @property
    def leaves_out(self) -> bool:
        """Whether the request asks anyone away, by name or by kind."""
        return bool(self.absent_present or self.absent_company)


def fold(text: str) -> str:
    """The text lower-case and without its accents, as names are compared."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


@dataclass(frozen=True)
class WhenLink:
    """The days the request's photos were taken in; None is no bound."""

    start: date | None = None
    end: date | None = None
    reasons: tuple[Reason, ...] = ()
    # "The lake in summer": only these days, of every year inside the bounds; None is all.
    yearly: YearlyDays | None = None
    # Time words that mean a particular time nothing could date: no film can answer them.
    unread: str = ""

    @property
    def dated(self) -> bool:
        """Whether the request's time words set any date filter."""
        return bool(self.start or self.end or self.yearly)

    def holds(self, day: date) -> bool:
        """Whether a picture taken that day is inside the request's dates."""
        return (
            (self.start is None or day >= self.start)
            and (self.end is None or day <= self.end)
            and (self.yearly is None or self.yearly.holds(day))
        )

    def said(self) -> str:
        """The dates as the trace and the report print them."""
        bounds = f"{self.start or 'any time'} to {self.end or 'open'}"
        if self.yearly is None:
            return bounds
        days = self.yearly.said()
        return f"{days}, {bounds}" if self.start or self.end else f"{days} of every year"


def link_when(
    request: str,
    when: Sequence[str],
    who: WhoLink,
    household: Household,
    asker: Asker,
    *,
    today: date,
    lexicon: Lexicon | None = None,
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
    # A holiday is a day of its year: the dates question reads it.
    if (when or years) and not _names_a_feast(when, lexicon):
        span = named_span(
            request,
            when or years,
            [int(year) for year in years],
            asker,
            today=today,
            hemisphere=household.hemisphere,
            year_of=lambda: [start.year] if (start := ask_dates()[0]) else [],
        )
        if span is not None:
            dated = WhenLink(span.start, span.end, yearly=span.yearly)
            return replace(dated, reasons=(Reason(said or years[0], span.rule, dated.said()),))
    start, end = ask_dates()
    rule = "the model dated it from the facts given (births, moving-in dates, years you wrote)"
    outcome = f"{start or 'any time'} to {end or 'open'}"
    return WhenLink(start, end, (Reason(said, rule, outcome),))


def _names_a_feast(when: Sequence[str], lexicon: Lexicon | None) -> bool:
    return lexicon is not None and any(
        lexicon.is_feast(word) for span in when for word in words_of(span)
    )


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
    # "At home" and the request's own "home" are one phrase, asked once.
    said_words = {word for phrase in phrases for word in words_of(phrase)} | GLUE
    also = [phrase for phrase in whose if not set(words_of(phrase)) <= said_words]
    phrases = list(dict.fromkeys((*phrases, *also)))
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
        f'"{phrase}": {option.split(":")[0]} ({tally(votes)})'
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


def tally(votes: Counter[str]) -> str:
    """The votes of a choice, as the trace prints them."""
    if not votes:
        return "no majority: the first option"
    return ", ".join(f"{option} {count}/3" for option, count in votes.most_common())
