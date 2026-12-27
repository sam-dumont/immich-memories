"""The pool: the pictures a request can be filmed from, and whether that is enough.

The linked request narrows the library filter by filter: when, who, where, what the library
measures, then caption grammar on the subject. No model looks at a picture here and nothing
ranks them: the pool goes whole to the regular engine, which chooses. Every filter records how
many pictures it kept and why, so the trace and a report show where a request was lost.
"""

from __future__ import annotations

import bisect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from types import MappingProxyType, SimpleNamespace
from typing import Protocol, cast

from immich_memories.analysis.corpus.moment_grouping import EPISODE_WINDOW_MINUTES
from immich_memories.analysis.sources.person_presence import children_on_assets, present_on_assets
from immich_memories.api.models import Asset, Person
from immich_memories.api.person_expression import PersonExpression
from immich_memories.config.models.automation import TripsConfig
from immich_memories.free_text import caption_words
from immich_memories.free_text.companions import UNSAID, Shown
from immich_memories.free_text.exclusions import LeftOut
from immich_memories.free_text.faceless import FaceReader, faceless
from immich_memories.free_text.facts import (
    LibraryFacts,
    TripRules,
    farthest_trip,
    first_pictures,
    last_pictures,
    occasion_day,
)
from immich_memories.free_text.grammar import free_tier, is_about, subject_head
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPicture, LibraryView
from immich_memories.free_text.linking import Household, Reason, WhenLink, WhereLink, WhoLink
from immich_memories.free_text.pool_questions import (
    one_occasion,
    one_particular_place,
    other_names,
    printed_words,
)
from immich_memories.free_text.reading import Asker, Reading, words_of
from immich_memories.free_text.scopes import PER_PICTURE_SCOPES, in_place
from immich_memories.free_text.subject import Subject

# Fewer pictures than this make a short film: the engine used about four a year from a pet's pool.
THIN_BELOW = 12

# The document head's label for an ordinary photograph; None is a picture nothing labelled.
_PHOTOGRAPH = frozenset({None, "photograph"})


POSSIBLE, THIN, NOT_POSSIBLE = "possible", "thin", "not possible"
# A caption-dependent request whose window still needs preparing (#2045): never answered
# as "not possible" -- the pool itself is simply not known yet.
NEEDS_PREPARATION = "needs preparation"


@dataclass(frozen=True)
class Translation:
    """The request as read and linked: what the pool is built from."""

    reading: Reading
    who: WhoLink
    when: WhenLink
    where: WhereLink
    facts: LibraryFacts
    subject: Subject
    # What it asked away besides people: a subject, a place, a kind of picture.
    left_out: LeftOut = field(default_factory=LeftOut)


@dataclass(frozen=True)
class Step:
    """One filter of the funnel: how many pictures it kept, and why."""

    name: str
    kept: int
    reason: Reason


@dataclass(frozen=True)
class Pool:
    """The pictures the engine films from, the funnel that found them, and the verdict."""

    pictures: tuple[LibraryPicture, ...]
    funnel: tuple[Step, ...]
    # "possible", "thin" (a short film), "not possible" (no film) or "needs preparation"
    # (a caption-dependent request on an unprepared window: not yet known either way).
    verdict: str
    why: str
    # The request asks for one single occasion: the special-day product films it.
    one_occasion: bool = False
    # The day an undated occasion's pictures show its people together.
    day: date | None = None
    # Why the request is, or is not, one single occasion; None when it was not asked.
    occasion: Reason | None = None
    # The words searched for as printed in the photos (OCR): private, like a place name.
    printed: tuple[str, ...] = ()
    # The pictures whose printed text reads those words: in the pool on that evidence alone.
    anchors: frozenset[str] = frozenset()
    # What the request asked left out ("no toy cars"): carried so a film made from this pool
    # can state it as a hard rule too, not only filter by it here (#2061).
    excluded: tuple[str, ...] = ()
    # A named person the request excluded ("without Cy"), by people-file id: carried so a
    # film made from this pool can check a selected carrier's own recognised faces, the way
    # a required person condition already is, instead of a caption that never names anyone.
    excluded_person_ids: tuple[str, ...] = ()


class _Funnel:
    def __init__(self, pictures: Sequence[LibraryPicture]) -> None:
        self.pictures = list(pictures)
        # A computed selection (one picture per person, one trip) is the film at any size.
        self.computed = False
        # Pictures whose printed text the request names: evidence for the subject by themselves.
        self.anchors: set[str] = set()
        self.printed: tuple[str, ...] = ()
        # How many pictures of the subject show each other thing asked, and the words the
        # captions could not tell: both belong in the verdict, so nothing is widened in silence.
        self.together: list[str] = []
        self.unsaid = ""
        # Who the request also names and nobody is: said with every verdict.
        self.unknown: tuple[str, ...] = ()
        self.one_occasion = False
        self.occasion: Reason | None = None
        self.day: date | None = None
        self.steps: list[Step] = [
            Step("library", len(self.pictures), Reason("", "every dated picture", "the library"))
        ]

    def keep(self, name: str, kept: Sequence[LibraryPicture], reason: Reason) -> None:
        self.pictures = list(kept)
        self.steps.append(Step(name, len(self.pictures), reason))


class PrintedText(Protocol):
    """Letters really in the photos: Immich's OCR search."""

    def pictures_reading(self, text: str) -> frozenset[str]:
        """The ids of the pictures whose printed text holds `text`."""
        ...


def build_pool(
    translation: Translation,
    view: LibraryView,
    household: Household,
    lexicon: Lexicon,
    asker: Asker,
    *,
    trips: TripRules | None = None,
    printed: PrintedText | None = None,
    faces: FaceReader | None = None,
    face_accounts: Mapping[str, str | frozenset[str]] = MappingProxyType({}),
    picture_accounts: Mapping[str, str] = MappingProxyType({}),
) -> Pool:
    """The pictures the linked request can be filmed from, filter by filter, with a verdict.

    A request the library cannot show says so with the filter that emptied it; a pool is never
    padded with pictures that do not mean the ask. `trips` are the trip-detection rules
    (the config's defaults when not given); `printed` searches the letters in the photos,
    and without it no printed word is looked for. In a household run (#2044), `view` already
    holds only the asking accounts' pictures, `picture_accounts` names each one's owner and
    `face_accounts` holds each face to its own account's pictures; empty outside one.
    `faces` reads the faces a request for no people still needs; without it an unread
    picture is judged by its caption alone, and the trace says how many were.
    """
    funnel = _Funnel(view.pictures)
    funnel.unknown = (*translation.who.unplaced, *translation.who.unproven)
    gone = translation.left_out.besides(translation.subject.heads)
    _when(funnel, translation.when)
    _present(funnel, translation.who, view, face_accounts, picture_accounts)
    _absent_present(funnel, translation.who, view, face_accounts, picture_accounts)
    rules = trips or TripsConfig()
    if not (printed and _printed(funnel, translation, printed, asker)):
        _where(funnel, translation, household, rules, lexicon, asker)
    _measured(funnel, translation.facts)
    _left_out(funnel, gone)
    leaves_out = bool(gone.phrases or translation.who.leaves_out)
    if not _computed(funnel, translation.facts, view, household, rules) and not _occasion(
        funnel, translation, view, rules, lexicon, asker
    ):
        names, names_reason = other_names(
            translation.reading.request, translation.subject, funnel.pictures, lexicon, asker
        )
        before = funnel.pictures
        _subject(funnel, translation.subject, names, gone.phrases, lexicon, names_reason)
        _beside(funnel, translation.subject, lexicon)
        if leaves_out:
            _dated_day(funnel, translation.when, before)
    _company(funnel, translation.who, lexicon, faces)
    if translation.who.absent_company == "children":
        _no_known_child(funnel, view, face_accounts, picture_accounts)
    _described(funnel, translation.who, lexicon)
    return _verdict(
        funnel,
        tuple(dict.fromkeys((*gone.phrases, *_company_exclusions(translation.who, view)))),
        translation.who.absent_present,
    )


def undated_pool(view: LibraryView, when: WhenLink) -> Pool:
    """No pool for a request whose time words nothing could date: any other day would be a
    film of something else."""
    funnel = _Funnel(view.pictures)
    rule = "these words mean a particular time and gave no dates"
    funnel.keep("when", [], Reason(when.unread, rule, "no picture can be matched to it"))
    why = (
        f'"{when.unread}" says when, but not which days: write a year, a month, a season or '
        "someone's age instead"
    )
    return replace(_verdict(funnel), why=why)


def nobody_pool(view: LibraryView, who: WhoLink) -> Pool:
    """No pool for a request about someone the people file does not know: a film of anyone is
    a film of somebody else."""
    funnel = _Funnel(view.pictures)
    why = "; ".join(who.unplaced)
    rule = "the request is about someone your people file does not have"
    funnel.keep("who", [], Reason("", rule, why))
    fix = "give them that role or name in your people, or ask by a name it has"
    return replace(_verdict(funnel), why=f"{why}: {fix}")


def _left_out(funnel: _Funnel, gone: LeftOut) -> None:
    # Before the film is a computed selection, one occasion's day or a subject, so every one of
    # them is made of what is left, and before anything that would read it as the ask.
    if not gone.phrases or gone.reason is None:
        return
    kept = [picture for picture in funnel.pictures if not gone.shows(picture)]
    funnel.keep("left out", kept, gone.reason)


def _dated_day(funnel: _Funnel, when: WhenLink, before: Sequence[LibraryPicture]) -> None:
    # An occasion the request dates to one day is that day even when no caption says so ("the
    # birth of my son"). The special day's film can't leave anything out, so the pool is the day.
    if funnel.pictures or not funnel.one_occasion or when.start is None or when.start != when.end:
        return
    rule = "one occasion the request dates to one day; no caption has to show it"
    funnel.keep("dated day", before, Reason("", rule, f"the day's pictures, {when.start}"))


def _company_exclusions(who: WhoLink, view: LibraryView) -> tuple[str, ...]:
    # Carried alongside the left-out phrases so a film made from this pool can state every
    # one of the request's exclusions as a hard rule, not only filter the pool by it (#2061).
    # Bare nouns, no "no"/"not" of their own (round 3): the brief's own "must not show:"
    # already carries the single negation; "must not show: no people" reads as a double one.
    phrases = []
    if who.absent_company:
        phrases.append(who.absent_company)
    if who.absent_present:
        phrases.append(_names(view, frozenset(who.absent_present)))
    return tuple(phrases)


def _when(funnel: _Funnel, when: WhenLink) -> None:
    if not when.dated:
        return
    kept = [picture for picture in funnel.pictures if when.holds(picture.taken_at.date())]
    funnel.keep("when", kept, Reason("", "taken inside the request's dates", when.said()))


def _where(
    funnel: _Funnel,
    translation: Translation,
    household: Household,
    trips: TripRules,
    lexicon: Lexicon,
    asker: Asker,
) -> None:
    facts = translation.facts
    if facts.places:
        # Immich's place names say where more precisely than a scope around home.
        kept = [picture for picture in funnel.pictures if facts.placed(picture)]
        named = ", ".join(value for _, value in facts.places)
        funnel.keep("place names", kept, Reason(named, "Immich's place names", named))
        return
    require_gps, why = needs_gps(translation, lexicon, asker)
    placed = in_place(
        translation.where, funnel.pictures, household.homes, trips, require_gps=require_gps
    )
    if placed:
        kept, reason = placed
        if why:
            reason = Reason(reason.said, f"{reason.rule}; {why.rule}", reason.outcome)
        funnel.keep("where", kept, reason)


def needs_gps(
    translation: Translation, lexicon: Lexicon, asker: Asker
) -> tuple[bool, Reason | None]:
    """Whether the place scope must see GPS on a picture: the scopes around a home, where the
    subject is one particular place ("our house"). The pool and preparation both ask here."""
    if translation.where.scope in PER_PICTURE_SCOPES and translation.subject.main:
        return one_particular_place(translation.reading, translation.subject, lexicon, asker)
    return False, None


def _measured(funnel: _Funnel, facts: LibraryFacts) -> None:
    if facts.picture_kinds:
        kept = [picture for picture in funnel.pictures if facts.of_kind(picture)]
        kinds = ", ".join(facts.picture_kinds)
        reason = Reason(kinds, "the kind of picture preparation labelled", kinds)
    else:
        # A film is made of photographs unless the request names another kind of picture.
        kept = [p for p in funnel.pictures if p.picture_kind in _PHOTOGRAPH]
        reason = Reason("", "no kind of picture named", "photographs and videos, no screens")
    funnel.keep("kind of picture", kept, reason)
    if facts.sharpness is not None and facts.sharpness_line is not None:
        kept = [picture for picture in funnel.pictures if facts.sharp_enough(picture)]
        rule = f"the engine's sharpness line ({facts.sharpness_line:.1f})"
        funnel.keep("sharpness", kept, Reason(facts.sharpness, rule, f"{facts.sharpness} it"))


def _computed(
    funnel: _Funnel,
    facts: LibraryFacts,
    view: LibraryView,
    household: Household,
    trips: TripRules,
) -> bool:
    # A computed selection is the film: the subject does not narrow it.
    if facts.extreme == "farthest":
        trip = farthest_trip(funnel.pictures, household.homes, trips) if household.homes else None
        if trip is None:
            why = "no trip away from a known home" if household.homes else "no home known"
            funnel.keep("farthest", [], Reason("farthest", why, "nothing to measure from"))
            return True
        kept = [picture for picture in funnel.pictures if picture.asset_id in trip.asset_ids]
        funnel.keep("farthest", kept, Reason("farthest", trip.reason, "that whole trip"))
        funnel.computed = True
        return True
    if not facts.people:
        return False
    people = [view.people[person] for person in facts.people if person in view.people]
    if facts.extreme in {"first", "last"}:
        chosen = (first_pictures if facts.extreme == "first" else last_pictures)(
            funnel.pictures, people
        )
        ids = {picture.asset_id for picture in chosen.values()}
        kept = [picture for picture in funnel.pictures if picture.asset_id in ids]
        rule = f"each person's {facts.extreme} picture, by their recognised face"
        funnel.keep(facts.extreme, kept, Reason(facts.extreme, rule, f"{len(chosen)} people"))
        funnel.computed = True
        return True
    wanted = set(facts.people)
    kept = [picture for picture in funnel.pictures if wanted & picture.people]
    rule = "a recognised face of anyone the request counted"
    funnel.keep("faces", kept, Reason(f"{len(wanted)} people", rule, "any of them"))
    return False


def _occasion(
    funnel: _Funnel,
    translation: Translation,
    view: LibraryView,
    trips: TripRules,
    lexicon: Lexicon,
    asker: Asker,
) -> bool:
    # One undated occasion ("our wedding") is the day whose pictures of it show everyone it
    # belongs to on the picture itself; that day is the film, whatever else it shows.
    words = translation.subject.words
    if not words:
        return False
    # "The church at night" is not whatever else that church's busiest day shows.
    shown = translation.subject.shown
    together = [
        picture
        for picture in funnel.pictures
        if all(asked.in_caption(picture.caption or "", lexicon) for asked in shown)
    ]
    funnel.one_occasion, reason = one_occasion(
        translation.reading.request, translation.subject, lexicon, asker
    )
    funnel.occasion = reason
    if not funnel.one_occasion or translation.when.start or translation.when.end:
        return False
    who = translation.who
    belongs = [person for person in who.anchors if person not in who.only_whose]
    found = occasion_day(
        together or funnel.pictures, words, belongs, max_gap_days=trips.max_gap_days
    )
    said = ", ".join(words)
    if found.many:
        # The model judges the words alone; the library says how often it happened.
        funnel.one_occasion = False
        rule = f"{reason.rule}, but the library shows it many times"
        funnel.occasion = Reason(said, rule, f"many occasions: {found.reason}")
        return False
    if found.day is None:
        seen = "; ".join(
            f"{day} ({count} photos, showing {_names(view, people)})"
            for day, count, people in found.found
        )
        outcome = found.reason + (f": found {seen}" if seen else "")
        funnel.keep("occasion", [], Reason(said, reason.rule, outcome))
        return True
    funnel.day = found.day
    kept = [picture for picture in funnel.pictures if picture.taken_at.date() == found.day]
    funnel.keep("occasion", kept, Reason(said, reason.rule, found.reason))
    funnel.computed = True
    return True


def _names(view: LibraryView, people: frozenset[str]) -> str:
    known = sorted(view.people[person].name for person in people if person in view.people)
    return ", ".join(known) or "nobody known"


def _as_asset(picture: LibraryPicture, picture_accounts: Mapping[str, str]) -> Asset:
    """A thin stand-in so `present_on_assets` can read a free-text picture's own faces.

    Outside a household run `picture_accounts` is empty and every face counts everywhere,
    as it always has. Structural only (`id`, `people`, `access_accounts`): the real type
    keeps the contract honest for every other reader of `present_on_assets`.
    """
    owner = picture_accounts.get(picture.asset_id)
    return cast(
        Asset,
        SimpleNamespace(
            id=picture.asset_id,
            people=[Person(id=person_id) for person_id in picture.people],
            access_accounts=(owner,) if owner else (),
        ),
    )


def _present(
    funnel: _Funnel,
    who: WhoLink,
    view: LibraryView,
    face_accounts: Mapping[str, str | frozenset[str]],
    picture_accounts: Mapping[str, str],
) -> None:
    # A person is present strictly on the picture their own face is recognised on, never
    # spread to the rest of its episode (#1954): better lose a picture than bundle in one
    # a baby feeding against a chest or a child seen from behind only looks like it is in.
    # Several named people are "any of them", read the same way the fetch reads an OR
    # (`present_on_assets`, `api/person_scope.py`): one shared rule, never a second. In a
    # household run, `face_accounts` holds each face strictly to its own account's
    # pictures (#2044): a household never lets a face count on another account's copy.
    if not who.present:
        return
    leaves = tuple(PersonExpression("person", value=person_id) for person_id in who.present)
    condition = leaves[0] if len(leaves) == 1 else PersonExpression("any", children=leaves)
    assets = [_as_asset(picture, picture_accounts) for picture in funnel.pictures]
    held = present_on_assets(assets, condition, face_accounts=face_accounts)
    kept = [picture for picture in funnel.pictures if picture.asset_id in held]
    rule = "a recognised face of theirs on the picture itself"
    # The trace names them, never by their Immich id: a report turns a name into a role.
    named = _names(view, frozenset(who.present))
    funnel.keep("who", kept, Reason(named, rule, "they are there"))


def _absent_present(
    funnel: _Funnel,
    who: WhoLink,
    view: LibraryView,
    face_accounts: Mapping[str, str | frozenset[str]],
    picture_accounts: Mapping[str, str],
) -> None:
    # A negated name or role ("without Cy") excludes exactly that face, never requires it
    # (#2061): the opposite of `_present`, on the same strict per-picture rule. A household
    # run's `face_accounts` holds each face to its own account the same way `_present` does
    # (#2044, #2055): a face excluded on one account never drops another account's picture
    # of someone else wearing the same name.
    if not who.absent_present:
        return
    excluded = frozenset(who.absent_present)
    leaves = tuple(PersonExpression("person", value=person_id) for person_id in excluded)
    condition = leaves[0] if len(leaves) == 1 else PersonExpression("any", children=leaves)
    assets = [_as_asset(picture, picture_accounts) for picture in funnel.pictures]
    held = present_on_assets(assets, condition, face_accounts=face_accounts)
    kept = [picture for picture in funnel.pictures if picture.asset_id not in held]
    named = _names(view, excluded)
    rule = "excluded by their own recognised face, strictly per picture"
    funnel.keep("absent who", kept, Reason(named, rule, "they are not there"))


def _printed(funnel: _Funnel, translation: Translation, printed: PrintedText, asker: Asker) -> bool:
    # A word printed in a photo (a club's name on a jersey) vouches for the photo's episode: the
    # event decides where, and the subject is then read inside it. A name no picture reads is
    # not found, and the pool says so rather than filming any ride.
    request = translation.reading.request
    reading = translation.reading
    words, reason = printed_words(
        request,
        reading.when,
        translation.subject,
        asker,
        where=reading.where,
        who=translation.who.words,
    )
    if not words:
        return False
    funnel.printed = words
    found = frozenset().union(*(printed.pictures_reading(word) for word in words))
    anchors = [picture for picture in funnel.pictures if picture.asset_id in found]
    funnel.anchors = {picture.asset_id for picture in anchors}
    kept = _in_episodes(funnel.pictures, [picture.taken_at for picture in anchors])
    outcome = f"{len(anchors)} pictures read {', '.join(words)}; their episodes are the scope"
    funnel.keep("printed text", kept, Reason(reason.said, reason.rule, outcome))
    return True


def _in_episodes(
    pictures: Sequence[LibraryPicture], moments: Sequence[datetime]
) -> list[LibraryPicture]:
    times = sorted(moments)
    episode = timedelta(minutes=EPISODE_WINDOW_MINUTES)

    def near(picture: LibraryPicture) -> bool:
        at = bisect.bisect_left(times, picture.taken_at - episode)
        return at < len(times) and times[at] <= picture.taken_at + episode

    return [picture for picture in pictures if near(picture)]


_CURATED_REQUIRED_KINDS = frozenset({"performers", "teens", "audience"})


def _company(
    funnel: _Funnel, who: WhoLink, lexicon: Lexicon, faces: FaceReader | None = None
) -> None:
    # A required ("positive") company stays on main's own WordNet match (#2061 round 4):
    # the curated list replacing it lost real photos (skiers, a father and son embracing)
    # whose captions use ordinary words WordNet already recognised as people. The curated
    # list is for the absent/excluded path, and for a kind main never had ("performers").
    if who.absent_company is not None:
        _drop_company(funnel, who.absent_company, faces)
    if who.company is None:
        return
    kind = who.company
    curated = kind in _CURATED_REQUIRED_KINDS
    young = kind == "children"

    def names_company(word: str) -> bool:
        if curated:
            found = caption_words.caption_kind_of(word)
            return found is not None and kind in ("people", found)
        return lexicon.is_human(word) and (not young or lexicon.is_young(word))

    kept = [
        picture
        for picture in funnel.pictures
        if any(names_company(word) for word in words_of(picture.caption or ""))
    ]
    rule = f"a caption naming {kind}" + (
        " (a curated word list)" if curated else " (WordNet's people words)"
    )
    if who.company_only:
        # "Only" filters, not just a trace note (#2061 round 3): a caption that also names a
        # different specific kind (an audience alongside the performers) is left out too.
        kept = [picture for picture in kept if not _names_another_kind(picture, kind)]
        rule += "; only that kind asked, a caption that also names another kind is left out"
    funnel.keep("company", kept, Reason(kind, rule, f"{kind} in the photos"))


def _no_known_child(
    funnel: _Funnel,
    view: LibraryView,
    face_accounts: Mapping[str, str | frozenset[str]],
    picture_accounts: Mapping[str, str],
) -> None:
    """Drop the pictures showing someone who was a child that day, whatever the caption says."""
    held = children_on_assets(
        [_as_asset(picture, picture_accounts) for picture in funnel.pictures],
        {picture.asset_id: picture.taken_at.date() for picture in funnel.pictures},
        {pid: until for pid, person in view.people.items() if (until := person.child_until)},
        face_accounts=face_accounts,
    )
    kept = [picture for picture in funnel.pictures if picture.asset_id not in held]
    rule = "no recognised face of someone who was a child that day, by their birth date or role"
    funnel.keep("known children", kept, Reason("children", rule, "no children in the photos"))


def _described(funnel: _Funnel, who: WhoLink, lexicon: Lexicon) -> None:
    """Keep the captions naming the people asked for who are nobody of the owner's ("cyclists")."""
    if not who.described:
        return
    words = {form for word in who.described for form in (word, *lexicon.synonyms(word))}
    named = Shown(who.described[0], frozenset(words))
    kept = [p for p in funnel.pictures if named.in_caption(p.caption or "", lexicon)]
    said = ", ".join(who.described)
    rule = "a word for people that names no one of yours: a caption has to say it"
    funnel.keep("people named", kept, Reason(said, rule, f"captions naming {said}"))


def _names_another_kind(picture: LibraryPicture, kind: str) -> bool:
    # #2072: a performer shot with the audience in frame is still a performer shot -- the
    # crowd is what makes a concert a concert. Only a shot naming no performer at all (an
    # audience alone) must stay excluded; that one never reached `kept` to begin with, since
    # the caption never named a performer for `names_company` to match.
    allowed = {kind, "people"} | ({"audience"} if kind == "performers" else set())
    return any(
        (found := caption_words.caption_kind_of(word)) is not None and found not in allowed
        for word in words_of(picture.caption or "")
    )


def _drop_company(funnel: _Funnel, kind: str, faces: FaceReader | None) -> None:
    # Absence of people must not rely on captions alone (#2061): any detected face box,
    # named or not, proves someone is there even when the caption never writes a word for
    # people. A generic "people" absence drops every detected face; a specific kind
    # ("children", "teens", "performers", "audience") only drops that kind's own word.
    def named(picture: LibraryPicture) -> bool:
        return any(caption_words.shows_kind(word, kind) for word in words_of(picture.caption or ""))

    kept = [picture for picture in funnel.pictures if not named(picture)]
    rule = f"no caption naming {kind}"
    if kind == "people":
        kept, faced = faceless(kept, faces)
        rule += faced
    funnel.keep("absent company", kept, Reason(kind, rule, f"no {kind} in the photos"))


def _subject(
    funnel: _Funnel,
    subject: Subject,
    names: Sequence[str],
    excluded: Sequence[str],
    lexicon: Lexicon,
    other_names_reason: Reason | None,
) -> None:
    # Nothing is both the subject and left out, but the request's own nouns stay: "our cat, not
    # the neighbour's cats" still films a cat.
    own = {_head(word, lexicon) for word in subject.heads}
    gone = {_head(phrase, lexicon) for phrase in excluded} - own
    asked = [
        phrase
        for phrase in dict.fromkeys((*subject.main, *subject.extent))
        if _head(phrase, lexicon) not in gone
    ]
    inferred = [
        phrase
        for phrase in dict.fromkeys(names)
        if phrase not in asked and _head(phrase, lexicon) not in gone
    ]
    phrases = asked + inferred
    if not phrases:
        return
    about = (
        {p.asset_id for p in free_tier(funnel.pictures, asked, lexicon, excluded)}
        if asked
        else set()
    )
    # Another name for the subject is a guess about what the request means: it counts only as
    # what the caption is about, never as a place it merely mentions ("a toy on the beach"
    # is no scenery, #2125).
    about |= {
        p.asset_id for p in funnel.pictures if is_about(p.caption, inferred, excluded, lexicon)
    }
    about |= _shown_beside(funnel.pictures, subject, asked, lexicon)
    about |= _doing_it(funnel.pictures, subject.main, lexicon)
    kept = [p for p in funnel.pictures if p.asset_id in about or p.asset_id in funnel.anchors]
    rule = "caption grammar: a thing is the caption's subject, a scene counts anywhere"
    if inferred:
        rule += f"; {', '.join(inferred)} only as the caption's subject"
    if subject.also:
        rule += f"; a photo may also show {', '.join(subject.also)}, which alone does not count"
    if other_names_reason:
        rule += f"; {other_names_reason.rule}: {other_names_reason.outcome}"
    funnel.keep(
        "subject", kept, Reason(", ".join(phrases), rule, f"captions about {', '.join(phrases)}")
    )


def _doing_it(
    pictures: Sequence[LibraryPicture], main: Sequence[str], lexicon: Lexicon
) -> set[str]:
    """The pictures whose caption says the act another way: "a hiker" for "mountain hikes",
    whoever the caption is about."""
    act = Shown(" ".join(main), frozenset().union(*(lexicon.doings(word) for word in main)))
    return {p.asset_id for p in pictures if act.in_caption(p.caption or "", lexicon)}


def _shown_beside(
    pictures: Sequence[LibraryPicture], subject: Subject, asked: Sequence[str], lexicon: Lexicon
) -> set[str]:
    """The pictures that show the subject with everything asked beside it, whichever leads.

    "Buckets of flowers at a market" is the flowers at the market, though its grammar is about
    buckets. A caption led by a person stays out, as everywhere: "a man with a cat" is a man.
    """
    if not subject.shown:
        return set()
    return {
        picture.asset_id
        for picture in pictures
        if not lexicon.is_human(subject_head(picture.caption) or "")
        and any(_says(phrase, picture.caption or "", lexicon) for phrase in asked)
        and all(thing.in_caption(picture.caption or "", lexicon) for thing in subject.shown)
    }


def _says(phrase: str, caption: str, lexicon: Lexicon) -> bool:
    words = [Shown(word, frozenset({word, _head(word, lexicon)})) for word in words_of(phrase)]
    return all(word.in_caption(caption, lexicon) for word in words)


def _beside(funnel: _Funnel, subject: Subject, lexicon: Lexicon) -> None:
    """Keep the pictures whose caption also shows each other thing the request asks to see.

    Too few is a short film and none is no film, both said: a picture of only the head noun is
    not what was asked. What the captions cannot tell filters nothing, and the verdict says it.
    """
    heads = ", ".join(subject.main)
    for asked in subject.shown:
        before = funnel.pictures
        others = [
            phrase
            for phrase in (*subject.main, *subject.extent)
            if asked.of and not _belongs(phrase, asked.of, lexicon)
        ]
        free = {p.asset_id for p in free_tier(before, others, lexicon)} if others else set()
        kept = [
            picture
            for picture in before
            if picture.asset_id in funnel.anchors | free
            or asked.in_caption(picture.caption or "", lexicon)
        ]
        rule = "every other word a photo can show must be in its caption too"
        if kept or before:
            of = f"{len(before)} pictures" + (f" of {heads}" if heads else "")
            found = f"{len(kept)} of the {of}" if kept else f"none of the {of}"
            funnel.together.append(f"{found} also show {asked.word}")
        funnel.keep(f"with {asked.word}", kept, Reason(asked.word, rule, f"shows {asked.word}"))
        heads = f"{heads} and {asked.word}" if heads else asked.word
    if unsaid := subject.beside.unsaid:
        funnel.unsaid = f"{', '.join(unsaid)} filtered nothing: {UNSAID}"


def _belongs(phrase: str, heads: Sequence[str], lexicon: Lexicon) -> bool:
    word = _head(phrase, lexicon)
    return any(
        word == _head(head, lexicon)
        or word in lexicon.derived_nouns(head)
        or any(word == relative.word for relative in lexicon.relatives(head))
        for head in heads
    )


def _head(phrase: str, lexicon: Lexicon) -> str:
    last = words_of(phrase)[-1:]
    return (lexicon.noun_base(last[0]) or last[0]) if last else ""


def _verdict(
    funnel: _Funnel,
    excluded: tuple[str, ...] = (),
    excluded_person_ids: tuple[str, ...] = (),
) -> Pool:
    kept = funnel.pictures
    path = " -> ".join(f"{step.name} {step.kept}" for step in funnel.steps)
    if not kept:
        emptied = next(step for step in funnel.steps if step.kept == 0)
        verdict = NOT_POSSIBLE
        why = (
            f"nothing left after {emptied.name} ({emptied.reason.rule} -> "
            f"{emptied.reason.outcome}); searched {path}"
        )
    else:
        verdict = THIN if len(kept) < THIN_BELOW and not funnel.computed else POSSIBLE
        why = f"{len(kept)} pictures in the pool; searched {path}"
    if funnel.together and verdict != POSSIBLE:
        why = f"{'; '.join(funnel.together)}; {why}"
    if funnel.unsaid:
        why = f"{funnel.unsaid}; {why}"
    if funnel.unknown:
        why = f"{'; '.join(funnel.unknown)}; {why}"
    return Pool(
        pictures=tuple(kept),
        funnel=tuple(funnel.steps),
        verdict=verdict,
        why=why,
        one_occasion=funnel.one_occasion,
        day=funnel.day,
        occasion=funnel.occasion,
        printed=funnel.printed,
        anchors=frozenset(funnel.anchors),
        excluded=excluded,
        excluded_person_ids=excluded_person_ids,
    )
