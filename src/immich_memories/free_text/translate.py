"""A request, start to finish: read, linked, its subject found, and its pool built.

The order is the design's: the model reads the words into parts, code links who and when,
the subject comes from the what-spans, and only then is where linked, because a place phrase
counts only by its words beyond the subject's own nouns.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from types import MappingProxyType

from immich_memories.free_text.exclusions import (
    LeftOut,
    nobody_by_their_faces,
    read_left_out,
    with_library_facts,
    without_left_out,
)
from immich_memories.free_text.faceless import FaceReader
from immich_memories.free_text.facts import LibraryFacts, TripRules, link_facts
from immich_memories.free_text.homes import homes_over_time
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryView
from immich_memories.free_text.linking import (
    FILTERS_NOTHING,
    Household,
    Reason,
    WhenLink,
    WhereLink,
    WhoLink,
    link_when,
    link_where,
    settle_undated,
)
from immich_memories.free_text.people import link_who
from immich_memories.free_text.pool import (
    NEEDS_PREPARATION,
    Pool,
    PrintedText,
    Translation,
    build_pool,
    nobody_pool,
    undated_pool,
)
from immich_memories.free_text.pool_questions import lasts_one_day, one_occasion
from immich_memories.free_text.preparation import NeedsPreparationPreview
from immich_memories.free_text.preparation_scope import PlaceFilter, place_filter
from immich_memories.free_text.reading import Asker, Reading, read_request, words_of
from immich_memories.free_text.subject import Subject, build_subject, recover_undated_subject

# What `prepare_window` hands back: the refreshed view, and the account scope read fresh
# from it (#2044) -- empty outside a household run.
_PreparedView = tuple[LibraryView, Mapping[str, str], Mapping[str, str | frozenset[str]]]


@dataclass(frozen=True)
class Ask:
    """A request as read and linked, and the pool it can be filmed from."""

    translation: Translation
    pool: Pool

    @property
    def request(self) -> str:
        """The request as typed."""
        return self.translation.reading.request


def household_of(view: LibraryView, *, home_base: tuple[float, float] | None = None) -> Household:
    """The people file, its owner, the homes the pictures show (else the configured one), and
    the hemisphere: the configured home's, else the latest home's, else the north."""
    homes = homes_over_time(view.pictures, home_base)
    latitude = home_base[0] if home_base else homes[-1].latitude if homes else 0.0
    return Household(view.people, view.owner_id, homes, "south" if latitude < 0 else "north")


def translate(
    request: str,
    view: LibraryView,
    household: Household,
    lexicon: Lexicon,
    asker: Asker,
    *,
    today: date,
    trips: TripRules | None = None,
    printed: PrintedText | None = None,
    faces: FaceReader | None = None,
    face_accounts: Mapping[str, str | frozenset[str]] = MappingProxyType({}),
    picture_accounts: Mapping[str, str] = MappingProxyType({}),
    prepare_window: Callable[[WhenLink, PlaceFilter | None], _PreparedView] | None = None,
) -> Ask:
    """Translate a request against the library: every decision keeps its reason for the trace.

    In a household run (#2044), `view` already holds only the pictures the asking accounts
    can see, and `face_accounts`/`picture_accounts` carry that same scope into the pool.
    `faces` reads, for a request for no people, the faces no preparation read (#2327).

    `prepare_window`, when given, is called with the request's own dates, and the test for
    the pictures its place could keep when metadata alone settles that place (#2749: "at
    home" never prepares the pictures taken away), once the subject is known, and only when
    the reading depends on a caption (`_depends_on_captions`): a
    person or a computed selection (a trip, someone's first or last picture) reads faces
    and GPS, never a caption, so it never pays to prepare a window (#2045). It returns the
    freshly prepared view and the account scope read fresh from it, both of which replace
    `view`/`face_accounts`/`picture_accounts` for everything that follows: a picture
    preparation just discovered needs its own owner, not the stale, pre-preparation one
    (#2044), and the subject itself is rebuilt from the view's now-current captions, so the
    first request to read an unprepared window gets the same subject a second one would.
    A dry run's `prepare_window` raises `NeedsPreparationPreview` instead of returning: the
    pool is not known either way yet, so none is built, and the request answers
    "needs preparation", never "not possible" (#2045).
    """
    reading = read_request(request, asker)
    filed = {w for span in (*reading.when, *reading.where, *reading.what) for w in words_of(span)}
    who = link_who(request, reading.who, household, lexicon, asker, elsewhere=filed)
    if who.nobody:
        # Nothing further to read: the film would be of anyone.
        unmet = Translation(reading, who, WhenLink(), WhereLink(), LibraryFacts(), Subject())
        return Ask(unmet, nobody_pool(view, who))
    gone = read_left_out(request, who, household, lexicon, asker)
    reading = without_left_out(reading, gone)
    who, gone = nobody_by_their_faces(who, gone)
    # Dated without what is left out: "not in winter" is no winter to look in.
    asked = gone.kept_request
    when = link_when(asked, reading.when, who, household, asker, today=today, lexicon=lexicon)
    if when.start is when.end is None:
        reading = recover_undated_subject(reading, lexicon)
        when = settle_undated(when, replace(reading, request=asked), asker)
    if when.unread:
        # Nothing further to read: the request has no days to look in.
        untold = Translation(reading, who, when, WhereLink(), LibraryFacts(), Subject(), gone)
        return Ask(untold, undated_pool(view, when))
    facts = link_facts(gone.kept_request, view, lexicon)

    def read_subject(view: LibraryView, dates: WhenLink) -> Subject:
        captions = [picture.caption for picture in view.pictures]
        named = {word for _, place in facts.places for word in words_of(place)}
        return build_subject(
            reading,
            household,
            captions,
            lexicon,
            asker,
            dated=dates.dated,
            somebody=bool(who.present),
            named=named,
        )

    subject = read_subject(view, when)
    when = _looked_for(when, subject, lexicon)
    when = _one_day_occasion(request, when, subject, lexicon, asker)
    # Linking a place reads no caption (the subject's words come from the request), so it comes
    # first and tells preparation which pictures are worth reading.
    where = _where(request, reading, subject, household, asker)
    gone = with_library_facts(gone, view, lexicon)
    translation = Translation(reading, who, when, where, facts, subject, gone)
    if prepare_window is not None and _depends_on_captions(subject, who, gone):
        place = place_filter(translation, household, lexicon, asker, trips=trips, printed=printed)
        try:
            view, picture_accounts, face_accounts = prepare_window(when, place)
        except NeedsPreparationPreview as preview:
            return Ask(translation, Pool((), (), NEEDS_PREPARATION, preview.why))
        subject = read_subject(view, when)
        facts = link_facts(gone.kept_request, view, lexicon)
        gone = with_library_facts(gone, view, lexicon)
        translation = Translation(reading, who, when, where, facts, subject, gone)
    pool = build_pool(
        translation,
        view,
        household,
        lexicon,
        asker,
        trips=trips,
        printed=printed,
        faces=faces,
        face_accounts=face_accounts,
        picture_accounts=picture_accounts,
    )
    return Ask(translation, pool)


def _looked_for(when: WhenLink, subject: Subject, lexicon: Lexicon) -> WhenLink:
    """The same dates, the trace no longer saying "at night" filters nothing when it does."""
    if not any(lexicon.is_time_of_day(asked.word) for asked in subject.shown):
        return when
    outcome = "any time: the subject looks for them in the captions"
    said = [
        replace(reason, outcome=outcome) if reason.outcome == FILTERS_NOTHING else reason
        for reason in when.reasons
    ]
    return replace(when, reasons=tuple(said))


def _where(
    request: str, reading: Reading, subject: Subject, household: Household, asker: Asker
) -> WhereLink:
    """Where the photos were taken, by the place words the subject does not already show.

    A trip with nothing else to show is the pictures taken away from home.
    """
    if subject.travels and household.homes:
        rule = "a trip is the pictures taken away from home"
        return WhereLink("trips", reasons=(Reason(" | ".join(reading.what), rule, "trips"),))
    return link_where(
        request, reading.where, subject.said, household, asker, whose=subject.beside.places
    )


def _one_day_occasion(
    request: str, when: WhenLink, subject: Subject, lexicon: Lexicon, asker: Asker
) -> WhenLink:
    """The request's dates, ended on their first day when they open one occasion of one day.

    "The birth of my son" is dated from the people file with no end: the occasion is that day
    (#2793). Settled before anything reads the dates, so preparation reads the day, the pool
    keeps the day, and the handoff films it as that special day even when no caption names
    the occasion. A start with no end that is many occasions, or one that lasted longer
    ("our honeymoon"), keeps its open window. One the request dates only by its year ("our
    trip 2024") is somewhere in that year.
    """
    if when.start is None or when.end is not None or not (subject.words or subject.travels):
        return when
    one, why = one_occasion(request, subject, lexicon, asker)
    if not one:
        return when
    said = " | ".join(reason.said for reason in when.reasons if reason.said)
    if (when.start.month, when.start.day) == (1, 1) and str(when.start.year) in words_of(request):
        # "Our mountain trip 2024" was read as opening on 1 January: a year is no day.
        end = when.start.replace(month=12, day=31)
        rule = f"one occasion: {why.rule}; dated by its year alone"
        return replace(
            when,
            end=end,
            reasons=(*when.reasons, Reason(said, rule, f"{when.start} to {end}")),
        )
    lasted, how_long = lasts_one_day(request, when.start, asker)
    if not lasted:
        return when
    rule = f"one occasion: {why.rule}; {how_long.rule}"
    ended = Reason(said, rule, f"{when.start} to {when.start}")
    return WhenLink(when.start, when.start, (*when.reasons, ended))


def _depends_on_captions(subject: Subject, who: WhoLink, gone: LeftOut) -> bool:
    """Whether any part of the reading needs a caption a prepared picture carries.

    The subject's own words (#2045), company ("with friends") and what is left out ("no cars",
    "no people") all read captions (#2068 extends this list; keep it the one predicate
    everything plugs into).
    """
    company = who.company or who.absent_company or (who.described or None)
    return bool(subject.words or subject.shown or gone.phrases) or company is not None
