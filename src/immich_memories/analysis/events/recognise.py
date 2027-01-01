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

import hashlib
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import chain

from immich_memories.analysis.events.advertised_courses import advertised_courses
from immich_memories.analysis.events.course_distance import CourseMatch, closest_course
from immich_memories.analysis.events.cross_reference import (
    COURSE_WORDS,
    course_pairs,
    cross_reference,
    distinctive,
    recorded_distance_fits,
    same_course,
)
from immich_memories.analysis.events.finder import Finding, Outing
from immich_memories.analysis.events.records import READER, Event, join, keep_event, named_events
from immich_memories.analysis.events.search import SearchUnavailable
from immich_memories.analysis.events.signs import (
    SignName,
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
    participant_crowd: bool = False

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
    found = replace(found, place=group.place, asked_about={**found.asked_about, "reader": READER})
    if group.sport:
        found = replace(found, asked_about=_recording_facts(found, group, seen))
    read = _sign_name(group)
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
    if found.status != "proven" and (name := _known_event(store, group, seen, found)):
        found = replace(found, name=name, source="another_year", status="proven", choices=())
    found = _with_course(found, _local_course(group, found.shown))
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


def _sign_name(group: Group) -> SignName | None:
    read = name_on_signs(group.signs, group.towns, group.people)
    if (
        read
        and read.sure
        and not recorded_distance_fits(words_of(read.name), group.sport, group.metres)
    ):
        read = replace(read, sure=False)
    return read


def _local_course(group: Group, name: str | None) -> CourseMatch | None:
    if not name or not group.metres:
        return None
    words = set(words_of(name))
    label = words - town_words(group.endpoints)
    printed: set[float] = set()
    for sign in group.signs:
        if not sign.proves or not is_a_sign(sign.lines):
            continue
        text = " ".join(sign.lines)
        if words <= set(words_of(text)):
            printed.update(advertised_courses(text, group.sport))
        elif label and label < words and any(set(words_of(line)) == label for line in sign.lines):
            # A separate picture supplied the town. Take only the printed
            # options beside this heading, without inferring another course.
            printed.update(advertised_courses(text))
    # The town and the course can be on separate signs. The already
    # established name supplies a nominal length only without a programme.
    return closest_course(group.metres, printed or advertised_courses(name, group.sport))


def _with_course(event: Event, match: CourseMatch | None) -> Event:
    if match is None:
        return event
    facts = dict(event.asked_about)
    facts["course_confidence"] = match.confidence
    facts.pop("course_metres", None)
    if match.confidence != "low":
        facts["course_metres"] = match.metres
    return replace(event, asked_about=facts)


def _needs_proof(group: Group, found: Event) -> bool:
    """A place and a sport alone do not turn an ordinary outing into a public event."""
    if found.status == "proven":
        return (
            found.source == "signs"
            and "course_confidence" in found.asked_about
            and not found.searches
        )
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
    confirming = before.shown is not None and before.source == "signs" and not before.searches
    if not confirming and not before.owes_a_search(about, now_db()):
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
    if confirming and (not before.name or plain(finding.name) != plain(before.name)):
        return asked
    towns = town_words(outing.towns)
    on_signs = before.choices if before.source == "signs" else ()
    said_there = (
        any(_says(finding.name, name, towns) for name in on_signs)
        if on_signs
        else any(seen[word] for word in _besides(towns, words_of(finding.name)) if len(word) > 3)
    )
    if confirming or _supported(finding, outing, said_there, seen):
        asked = _with_course(asked, finding.course_match)
        return replace(
            asked,
            asked_about={**asked.asked_about, "multiple_dates": finding.multiple_dates},
            name=finding.name,
            source="search",
            status="proven",
            page=finding.page,
            choices=(),
        )
    choices = tuple(dict.fromkeys((finding.name, *before.choices)))
    return replace(asked, source="search", status="question", page=finding.page, choices=choices)


def _supported(finding: Finding, outing: Outing, said_there: bool, seen: Counter[str]) -> bool:
    if not finding.name or not (said_there or outing.venue):
        return False
    words = words_of(finding.name)
    if not recorded_distance_fits(
        words, outing.sport, outing.metres, courses=finding.course_metres
    ):
        return False
    return length_stands(words, seen) or bool(
        outing.metres and finding.course_match and finding.course_match.confidence != "low"
    )


def _says(found: str, on_signs: str, towns: frozenset[str]) -> bool:
    """Whether a page's name holds the words of the one on the signs: "Bank Marathon" is the
    sign's "Oakford Marathon", and a village fair of that day is not. The page has proved the
    town already, so its name may leave the town out."""
    held = town_words({found}) | set(words_of(found))
    said = [word for word in words_of(on_signs) if word not in SMALL_WORDS and word != "km"]
    return all(is_town(word, held) for word in _besides(towns, said) or said)


def _besides(towns: frozenset[str], words: Iterable[str]) -> list[str]:
    return [word for word in words if not is_town(word, towns)]


def _word_key(outing: Event, word: str) -> str:
    """Compare a later name locally without keeping the picture text in the finding."""
    return hashlib.sha256(f"{outing.id}:{word}".encode()).hexdigest()


def _recording_facts(outing: Event, group: Group, seen: Counter[str]) -> dict[str, object]:
    towns = town_words((*group.towns, *group.endpoints, *group.people))
    witnessed = any(p.shows is not None for p in group.signs) or not COURSE_WORDS.isdisjoint(seen)
    return {
        **outing.asked_about,
        "sport": group.sport,
        "metres": group.metres,
        "event_seen": group.participant_crowd or witnessed,
        "sign_keys": [
            _word_key(outing, w)
            for w in seen
            if len(w) > 3 and distinctive(w) and not is_town(w, towns)
        ],
    }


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
    name = _known_event(store, recorded, Counter(), known)
    if not name:
        return known
    return keep_event(
        store,
        replace(known, name=name, status="proven", source="another_year", choices=(), page=None),
    )


def _known_event(store: Store, group: Group, seen: Counter[str], outing: Event) -> str | None:
    """The name of an event known from another time, whose words these signs carry too."""
    towns = town_words(group.towns)
    matches = set()
    for event in named_events(store):
        if event.name is None or event.source == "another_year" or not _comes_back(event, group):
            continue
        name = words_of(event.name)
        if _both_recorded(group, event):
            if _same_recorded_course(event, group, name, outing):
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


def _same_recorded_course(event: Event, group: Group, name: tuple[str, ...], outing: Event) -> bool:
    """Two editions can have different course lengths if the same name is visible."""
    if not event.place or not group.place or group.sport != event.asked_about.get("sport"):
        return False
    if not recorded_distance_fits(name, group.sport, group.metres):
        return False
    if metres_between(*event.place, *group.place) >= 4000:
        return False
    length = event.asked_about.get("metres")
    # Compare against the longer course, as in the annual outing study.
    if isinstance(length, (int, float)) and abs(length - group.metres) < 0.27 * max(
        length, group.metres
    ):
        if outing.asked_about.get("event_seen") is True:
            return True
        keys = outing.asked_about.get("sign_keys")
        return isinstance(keys, list) and any(
            _word_key(outing, word) in keys for word in name if distinctive(word)
        )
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
