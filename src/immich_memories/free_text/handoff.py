"""The handoff: what a translated request becomes for the regular engine.

A pool goes whole to the engine as the film's only material, with the request as its written
subject, so its pictures stand on that subject (`pool_is_subject`). One occasion of one day is
the special-day product's, which films the day and its occasion, unless the request leaves
something out: a day is filmed whole, and only a pool can leave a person or a thing out of it. A request the library cannot
show makes no film and says why.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from immich_memories.free_text.linking import Reason
from immich_memories.free_text.pool import NEEDS_PREPARATION, NOT_POSSIBLE
from immich_memories.free_text.pool_questions import tally
from immich_memories.free_text.reading import Asker, choose
from immich_memories.free_text.translate import Ask
from immich_memories.timeperiod import DateRange
from immich_memories.unfinished_period import OVERRIDE_FLAG, refusal, unfinished_until

_WHICH_EVENT = """The owner asked for a film of one occasion (owner_request). The library found these
occasions on that day. Which one is the occasion asked for? Pick one. Reason first. Return JSON."""

Route = Literal["pool", "special_day", "none"]
# The verdict of a request whose pool fits but whose period is not over (#3185): no film yet.
NOT_YET = "not yet"


@dataclass(frozen=True)
class CatalogueEvent:
    """One occasion the special-days catalogue holds on a day."""

    # None for a day catalogued before occasions had ids: the day is the occasion.
    event_id: str | None
    description: str


@dataclass(frozen=True)
class Film:
    """What the engine is handed: the route, what it films, and why."""

    route: Route
    reason: Reason
    # The pool route: the film's whole reach, and the subject it was curated for.
    asset_ids: tuple[str, ...] = ()
    subject: str = ""
    # The pool's first and last capture: the window Immich reads its pictures from.
    window: DateRange | None = None
    # What the request asked left out, carried into the brief as a hard rule (#2061).
    excluded: tuple[str, ...] = ()
    # A named person the request excluded, by people-file id, for the validation report to
    # check against a selected carrier's own recognised faces (#2061).
    excluded_person_ids: tuple[str, ...] = ()
    # The special-day route: the day, and the catalogued occasion on it when there is one.
    day: date | None = None
    event_id: str | None = None
    # A request refused because its period is not over (#3185): the period, and the first day
    # its film can be made, for a watcher such as the web client to offer the override.
    unfinished: tuple[str, date] | None = None

    def line(self) -> str:
        """The handoff as the trace prints it."""
        what = {
            "pool": "the engine films the pool as an album whose written subject is your words",
            "special_day": f"the special day {self.day}",
            "none": "no film",
        }[self.route]
        return f"{what}: {self.reason.outcome} ({self.reason.rule})"


def verdict_of(ask: Ask, film: Film | None) -> str:
    """The request's verdict: the pool's, unless the film is refused because its period is not
    over, which no pool can make possible today."""
    return NOT_YET if film is not None and film.unfinished else ask.pool.verdict


def film_for(
    ask: Ask,
    asker: Asker,
    *,
    events_on: Callable[[date], Sequence[CatalogueEvent]],
) -> Film:
    """Decide what the request is filmed as; `events_on` reads the catalogue for a day.

    "Not possible" is no film (#2138), with one exception: a single occasion the request
    itself dates to one day ("the birth of my son", from the people file) whose day has
    pictures past every filter but the caption subject is that special day; the occasion is
    the day, not something a caption must show. A window a
    caption-dependent request still needs prepared is "needs preparation": not yet known
    either way, and never reported as "not possible" (#2045). One single occasion with a
    day, found by its pictures or dated by the request, is that special day; the model picks
    between the occasions the catalogue holds on it. Otherwise the pool is the film's whole
    reach, and it always is when the request leaves someone or something out: no other route
    carries that to the cut.
    """
    pool = ask.pool
    leaves_out = bool(pool.excluded or pool.excluded_person_ids)
    if pool.verdict == NOT_POSSIBLE:
        if not leaves_out and (dated := _dated_day(ask)) is not None:
            why = "one occasion the request dates to one day, with pictures that day"
            why += f"; no caption shows {', '.join(ask.translation.subject.main) or 'it'}"
            return _special_day(ask.request, dated, why, events_on(dated), asker)
        return Film("none", Reason("", "not possible: no film", pool.why))
    if pool.verdict == NEEDS_PREPARATION:
        return Film("none", Reason("", "needs preparation: no film yet", pool.why))
    one_day = _one_day(ask)
    if one_day is not None and not leaves_out:
        day, why = one_day
        return _special_day(ask.request, day, why, events_on(day), asker)
    rule = "the pool is the film's whole reach"
    if one_day is not None:
        rule += "; a special day is filmed whole, and the request leaves something out"
    return Film(
        "pool",
        Reason("", rule, f"{len(pool.pictures)} pictures"),
        asset_ids=tuple(picture.asset_id for picture in pool.pictures),
        subject=ask.request,
        window=DateRange(
            start=min(picture.taken_at for picture in pool.pictures),
            end=max(picture.taken_at for picture in pool.pictures),
        ),
        excluded=pool.excluded,
        excluded_person_ids=pool.excluded_person_ids,
    )


def _dated_day(ask: Ask) -> date | None:
    """The day an empty pool still films: one occasion dated to one day by the request,
    emptied only by the caption subject, with pictures that day before it."""
    pool, when = ask.pool, ask.translation.when
    if not pool.one_occasion or when.start is None or when.start != when.end:
        return None
    steps = list(pool.funnel)
    emptied = next((at for at, step in enumerate(steps) if step.kept == 0), None)
    if emptied is None or emptied == 0 or steps[emptied].name != "subject":
        return None
    return when.start


def _one_day(ask: Ask) -> tuple[date, str] | None:
    pool, when = ask.pool, ask.translation.when
    if not pool.one_occasion:
        return None
    if pool.day is not None:
        return pool.day, "one occasion, on the day its pictures show its people together"
    # Translation already ended an open start that is one occasion of one day (#2793); a
    # window of several days (a season, a month, a range) or an open one is the pool, never
    # the one day it starts on (#2139).
    if when.start is None or when.end != when.start:
        return None
    return when.start, "one occasion, dated to one day"


def _special_day(
    request: str, day: date, why: str, events: Sequence[CatalogueEvent], asker: Asker
) -> Film:
    rule = f"{why}: the special-day product films it"
    if not events:
        return Film("special_day", Reason("", rule, f"{day}, not catalogued"), day=day)
    by_label = {event.description: event for event in events}
    picked, votes = choose(asker, _WHICH_EVENT, {"owner_request": request}, list(by_label))
    event = by_label[picked]
    if len(by_label) > 1:
        rule += f"; the model picked the day's occasion ({tally(votes)})"
    return Film(
        "special_day", Reason("", rule, f"{day}, {picked}"), day=day, event_id=event.event_id
    )


def refuse_unfinished(film: Film, ask: Ask, *, today: date, allowed: bool) -> Film:
    """No film of a request whose dates end in a period that is not over yet (#3185).

    "This year", or an age range still running, is filmable once it ends, unless the person
    asking allows it for this one film. A request with no end date is about everything up to
    now, as a person's film with no dates is, and stays allowed.
    """
    when = ask.translation.when
    if film.route == "none" or when.end is None:
        return film
    ready = unfinished_until(None, [when.end], today)
    if ready is None:
        return film
    if allowed:
        # The trace, and so the run's report, says the film was made early on purpose.
        made_early = f"{film.reason.rule}; made before its period is over, with {OVERRIDE_FLAG}"
        return replace(film, reason=replace(film.reason, rule=made_early))
    label = f"{when.start.isoformat() if when.start else 'Any time'} to {when.end.isoformat()}"
    return Film(
        "none",
        Reason("", "not possible yet: the period it asks for is not over", refusal(label, ready)),
        unfinished=(label, ready),
    )
