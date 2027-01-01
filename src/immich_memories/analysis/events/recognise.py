"""What event an outing was: read from its signs, looked up when that is allowed, and kept.

The finding belongs to the outing, so one readable banner names every picture of it. A film shows
a name when several of the household's own pictures carry it, when the same event is known from
another year and these signs carry its words, or when a page found on the web proves the date and
the place and the signs say it was that event, or that kind of event. One clear sign is enough to
start: without a page it is a question for the owner. So is a page without such a sign, since
something held that day in that town is no proof that anybody went, a distance nothing shows, or
two names on one outing. The owner's word outlasts all of this.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import chain

from immich_memories.analysis.events.cross_reference import (
    course_pairs,
    cross_reference,
    same_course,
)
from immich_memories.analysis.events.finder import Finding, Outing
from immich_memories.analysis.events.records import Event, join, keep_event, named_events
from immich_memories.analysis.events.search import SearchUnavailable
from immich_memories.analysis.events.signs import (
    SignPicture,
    is_a_sign,
    length_stands,
    name_on_signs,
    repeated_banners,
    words_by_picture,
)
from immich_memories.analysis.events.words import (
    SMALL_WORDS,
    YEAR,
    is_town,
    plain,
    town_words,
    words_of,
)
from immich_memories.db import Store, now_db
from immich_memories.tracks.events import EventShot
from immich_memories.tracks.line import metres_between

logger = logging.getLogger(__name__)

# An event comes back within this many days of its date, and not far from where it was.
_SAME_TIME_OF_YEAR = 9
_SAME_PLACE_DEGREES = 0.15
_ON_PICTURES = 2
_WORDS_ASKED = 3


@dataclass(frozen=True)
class Lookup:
    """A search service, by name, and how to ask it. `find` returns None when none may be made."""

    provider: str
    find: Callable[[Outing], Finding | None]


@dataclass(frozen=True)
class Group:
    """One outing: every picture of it, its signs as they read, and where it was.

    `outing` holds only what a search may be told; None when nothing may be asked (at home, or
    home unknown).
    """

    asset_ids: tuple[str, ...]
    span: tuple[datetime, datetime]
    signs: tuple[SignPicture, ...]
    towns: tuple[str, ...]
    people: tuple[str, ...] = ()
    # The places a start or finish sign names.
    places: tuple[str, ...] = ()
    place: tuple[float, float] | None = None
    outing: Outing | None = None
    sport: str = ""
    metres: float = 0.0
    endpoints: tuple[str, ...] = ()

    @property
    def evidence(self) -> int:
        """How many pictures show an event: the outings most worth a search come first."""
        return sum(picture.is_of_an_event for picture in self.signs)


def recognise(store: Store, group: Group, known: Event | None, lookup: Lookup | None) -> Event:
    """The outing's event as it now stands in the store, its pictures joined to it. A search
    that got no answer is not kept as one."""
    seen = Counter(chain.from_iterable(words_by_picture(group.signs).values()))
    found = replace(
        known or Event(*group.span), name=None, status="nothing", source=None, choices=(), page=None
    )
    found = replace(found, place=group.place)
    if group.sport:
        found = replace(
            found, asked_about={**found.asked_about, "sport": group.sport, "metres": group.metres}
        )
    read = name_on_signs(group.signs, group.towns, group.people)
    if read:
        found = replace(
            found,
            name=read.name if read.sure else None,
            source="signs",
            status="proven" if read.sure else "question",
            choices=() if read.sure else read.names,
        )
    elif group.places:
        found = replace(found, source="signs", status="question", choices=(" ".join(group.places),))
    if found.status != "proven" and (name := cross_reference(group)):
        found = replace(found, name=name, source="signs", status="proven", choices=())
    if found.status != "proven" and (name := _known_event(store, group, seen)):
        found = replace(found, name=name, source="another_year", status="proven", choices=())
    if lookup and group.outing and _needs_proof(group, found):
        banners = read.names if read else repeated_banners(group.signs, group.towns, group.people)
        outing = replace(group.outing, banner_names=banners, course_pairs=course_pairs(group))
        found = _searched(found, _asked(outing, seen), lookup, seen)
    if found.status == "nothing" and known is not None and known.status == "question":
        # A question stands until the owner answers it or something settles it.
        found = replace(
            found, status="question", source=known.source, choices=known.choices, page=known.page
        )
    return join(store, keep_event(store, found), group.asset_ids, group.span)


def _needs_proof(group: Group, found: Event) -> bool:
    """A place and a sport alone do not turn an ordinary outing into a public event."""
    if found.status == "proven":
        return False
    if group.evidence or found.choices or (group.outing and group.outing.venue):
        return True
    # Without captions, a single legible banner may be the only lead.
    return any(
        not p.captioned
        and p.proves
        and is_a_sign(p.lines)
        and any(line.isupper() for line in p.lines)
        for p in group.signs
    )


def _asked(outing: Outing, seen: Counter[str]) -> Outing:
    """Keep printed distances for local matching and detecting new evidence."""
    said = [w for w, n in seen.most_common() if w.endswith(" km") and n >= _ON_PICTURES]
    return replace(outing, signs=(*outing.signs, *said)[:_WORDS_ASKED])


def _searched(before: Event, outing: Outing, lookup: Lookup, seen: Counter[str]) -> Event:
    """What the search adds, when one is due. A name no page proves is dropped: such names were
    wrong far more often than right."""
    about = {
        "sport": outing.sport,
        "day": outing.start.date().isoformat(),
        "towns": [outing.venue] if outing.venue else list(outing.towns),
        "signs": [*outing.signs, *outing.places],
    }
    if not before.owes_a_search(about, now_db()):
        return before
    try:
        finding = lookup.find(outing)
    except SearchUnavailable as error:
        logger.info("The event lookup gave no answer: %s", error)
        return before
    if finding is None:
        return before
    asked = replace(
        before,
        provider=lookup.provider,
        searched_at=now_db(),
        searches=before.searches + 1,
        asked_about={**before.asked_about, **about},
    )
    if finding.name is None or finding.page is None:
        return asked
    towns = town_words(outing.towns)
    on_signs = before.choices if before.source == "signs" else ()
    said_there = (
        any(_says(finding.name, name, towns) for name in on_signs)
        if on_signs
        else any(seen[word] for word in _besides(towns, words_of(finding.name)) if len(word) > 3)
    )
    if (said_there or outing.venue) and length_stands(words_of(finding.name), seen):
        return replace(
            asked,
            name=finding.name,
            source="search",
            status="proven",
            page=finding.page,
            choices=(),
        )
    choices = tuple(dict.fromkeys((finding.name, *before.choices)))
    return replace(asked, source="search", status="question", page=finding.page, choices=choices)


def _says(found: str, on_signs: str, towns: frozenset[str]) -> bool:
    """Whether a page's name holds the words of the one on the signs: "Bank Marathon" is the
    sign's "Oakford Marathon", and a village fair of that day is not. The page has proved the
    town already, so its name may leave the town out."""
    held = town_words({found}) | set(words_of(found))
    said = [word for word in words_of(on_signs) if word not in SMALL_WORDS and word != "km"]
    return all(is_town(word, held) for word in _besides(towns, said) or said)


def _besides(towns: frozenset[str], words: Iterable[str]) -> list[str]:
    return [word for word in words if not is_town(word, towns)]


def revisit_recording(store: Store, known: Event | None) -> Event | None:
    """An earlier miss may now have a matching edition. Consult only saved facts."""
    if not known or known.status != "nothing" or known.source == "owner":
        return known
    sport, length = known.asked_about.get("sport"), known.asked_about.get("metres")
    if not isinstance(sport, str) or not sport or not isinstance(length, (float, int)):
        return known
    recorded = Group(
        (), (known.starts_at, known.ends_at), (), (), place=known.place, sport=sport, metres=length
    )
    name = _known_event(store, recorded, Counter())
    if not name:
        return known
    return keep_event(
        store,
        replace(known, name=name, status="proven", source="another_year", choices=(), page=None),
    )


def _known_event(store: Store, group: Group, seen: Counter[str]) -> str | None:
    """The name of an event known from another time, whose words these signs carry too."""
    towns = town_words(group.towns)
    matches = set()
    for event in named_events(store):
        if event.name is None or event.source == "another_year" or not _comes_back(event, group):
            continue
        name = words_of(event.name)
        if _both_recorded(group, event):
            if _same_recorded_course(event, group, name):
                matches.add(event.name)
            continue
        own = [w for w in name if w not in SMALL_WORDS and w != "km" and not is_town(w, towns)]
        carried = own and all(
            seen[word] >= _ON_PICTURES or seen[f"{word} km"] >= _ON_PICTURES for word in own
        )
        if (carried or _dated_banner(group, name)) and length_stands(name, seen):
            matches.add(event.name)
    return matches.pop() if len(matches) == 1 else None


def _both_recorded(group: Group, event: Event) -> bool:
    return bool(group.sport and event.asked_about.get("sport"))


def _same_recorded_course(event: Event, group: Group, name: tuple[str, ...]) -> bool:
    """Two editions can have different course lengths if the same name is visible."""
    if not event.place or not group.place or group.sport != event.asked_about.get("sport"):
        return False
    if metres_between(*event.place, *group.place) >= 4000:
        return False
    length = event.asked_about.get("metres")
    # Compare against the longer course, as in the annual outing study.
    if isinstance(length, (int, float)) and abs(length - group.metres) < 0.27 * max(
        length, group.metres
    ):
        return True
    return same_course(group, name)


def _dated_banner(group: Group, name: Sequence[str]) -> bool:
    """One full, dated name at one end and a separate picture of the other end that day."""
    day = group.span[0].date()
    ends = {EventShot.START, EventShot.FINISH}
    witnessed = [p for p in group.signs if p.shows in ends and p.taken.date() == day]
    for p in witnessed:
        if not p.proves or not is_a_sign(p.lines):
            continue
        words = words_of(" ".join(p.lines))
        if str(day.year) not in words or tuple(name) != tuple(
            w for w in words if w != str(day.year)
        ):
            continue
        if any(other.asset_id != p.asset_id and other.shows != p.shows for other in witnessed):
            return True
    return False


def _comes_back(event: Event, group: Group) -> bool:
    if event.place is None or group.place is None or event.starts_at.year == group.span[0].year:
        return False
    days = (event.starts_at.timetuple().tm_yday, group.span[0].timetuple().tm_yday)
    apart = abs(days[0] - days[1])
    return min(apart, 365 - apart) <= _SAME_TIME_OF_YEAR and all(
        abs(one - other) <= _SAME_PLACE_DEGREES
        for one, other in zip(event.place, group.place, strict=True)
    )


def event_title(name: str, years: Iterable[int]) -> str:
    """The film's title: the event, then its year ("Oakford Trail · 2024")."""
    shown = sorted(set(years))
    named = " ".join(YEAR.sub("", name).split()).strip(" -–·")
    return f"{named} · {shown[0]}" if len(shown) == 1 else named


def tidy(name: str, towns: Sequence[str]) -> str:
    """A looked-up name without the year and the town a site puts after a dash, and with a distance in km."""
    name = re.sub(r"(?<=\d) ?kilom[eè]t(?:re|er)s?\b", " km", name, flags=re.IGNORECASE)
    parts = [part.strip() for part in name.replace(" – ", " - ").split(" - ")]
    shown = town_words(towns)
    while len(parts) > 1 and all(
        is_town(w, shown) or YEAR.fullmatch(w) for w in words_of(parts[-1])
    ):
        parts.pop()
    words = " ".join(YEAR.sub("", " - ".join(parts)).split()).split()
    small = SMALL_WORDS | {"km"}
    return " ".join(w.lower() if i and plain(w) in small else w for i, w in enumerate(words))
