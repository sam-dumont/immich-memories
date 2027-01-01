"""What the outing did at a named venue. Event proof takes precedence."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from immich_memories.analysis.events.words import SMALL_WORDS, plain
from immich_memories.i18n import film_text

if TYPE_CHECKING:
    from collections.abc import Iterable

    from immich_memories.analysis.events.recognise import Group
    from immich_memories.analysis.events.recording import Recording
    from immich_memories.analysis.events.records import Event


def recorded_venue(recording: Recording | None, locale: str) -> str | None:
    """The same venue the route map shows, including its check of the actual laps."""
    if recording is None or recording.line is None or len(recording.line) < 2:
        return None
    from immich_memories.route_map import named_ways
    from immich_memories.route_map.course import Course
    from immich_memories.route_map.laps import circuits_on
    from immich_memories.route_map.plane import Plane

    lines = [recording.line]
    course = Course.of(lines, Plane.around(lines))
    sites = circuits_on(course, named_ways.passed_on(course, lines, locale))
    return sites[0].name if len(sites) == 1 else None


def activity_title(activity: str, venue: str, year: int, locale: str) -> str:
    """Use a sentence where the language has one and the place fits its grammar."""
    if activity == "ride" and venue.startswith(film_text("venue.circuit", locale) + " "):
        name = venue[0].lower() + venue[1:] if locale == "fr" else venue
        return film_text("venue.ride_circuit", locale, name=name, year=year)
    return f"{film_text(f'outing.{activity}', locale)} · {venue}, {year}"


def _activity(sport: str) -> str | None:
    return {
        "cycling": "ride",
        "running": "run",
        "walking": "walk",
        "hiking": "hike",
        "skiing": "ski",
    }.get(sport)


def recorded_title(recording: Recording, locale: str) -> str | None:
    """Activity and venue of a day, even with no reader or web access."""
    activity = _activity(recording.sport)
    if activity and (site := recorded_venue(recording, locale)):
        return activity_title(activity, site, recording.local_start.year, locale)
    return None


# Only the catalogue words are copied. Everything else on a ticket, including the
# recipient and any serial number after the heading, stays out of the finding.
_KINDS = ("circuit", "stadium", "velodrome", "ski", "climbing", "park")
_ACTIONS = (
    "outing.ride",
    "outing.run",
    "outing.hike",
    "outing.ski",
    "outing.walk",
    "venue.driving",
)


@lru_cache(maxsize=1)
def _labels() -> tuple[set[str], dict[str, str]]:
    from immich_memories.i18n import SUPPORTED_LOCALES

    classes = {
        plain(film_text(f"venue.{kind}", lang)) for kind in _KINDS for lang in SUPPORTED_LOCALES
    }
    actions = {plain(film_text(key, lang)): key for key in _ACTIONS for lang in SUPPORTED_LOCALES}
    return classes, actions


def _is_kind(text: str, kinds: set[str]) -> bool:
    kind, _, link = text.rpartition(" ")
    return text in kinds or (link in SMALL_WORDS and kind in kinds)


def _site(text: str, towns: tuple[str, ...], kinds: set[str]) -> str | None:
    """A full sign has a venue kind and its verified place, in either order."""
    name = text.partition("(")[0].strip()
    if not name or not all(c.isalpha() or c in " -'’" for c in name):
        return None
    for town in towns:
        before = plain(name).removesuffix(" " + plain(town))
        after = plain(name).removeprefix(plain(town) + " ")
        if after != plain(name) and after in kinds:
            return name
        if before != plain(name) and _is_kind(before, kinds):
            return name
    return None


def signed_venue(group: Group) -> dict[str, str]:
    """Record only a single unambiguous venue with an identifiable activity."""
    kinds, labels = _labels()
    lines = {s.strip() for pic in group.signs if pic.proves for s in pic.lines}
    # Recorded venues are established by the lap matcher. A sign beside an
    # unrelated route cannot override it, even when photographed twice.
    if group.sport or group.metres:
        return {}
    site = _repeated_site(group, kinds)
    if not site:
        return {}
    if site.isupper():
        site = " ".join(
            word.lower() if plain(word) in SMALL_WORDS else word.capitalize()
            for word in site.split()
        )
    activities = {
        key
        for line in lines
        for label, key in labels.items()
        if plain(line) == label or (len(label.split()) > 1 and plain(line).startswith(label + " "))
    }
    if len(activities) != 1:
        return {}
    return {"site": site, "activity": activities.pop()}


def venue_fallback(events: Iterable[Event], locale: str) -> str | None:
    """Keep local venue facts separate from event names and translate at playback."""
    from immich_memories.route_map.named_ways import VENUE_REACH
    from immich_memories.tracks.line import metres_between

    events = list(events)
    cards = set()
    for event in events:
        site = event.asked_about.get("site")
        key = event.asked_about.get("activity")
        if not isinstance(site, str) or not isinstance(key, str) or key not in _ACTIONS:
            continue
        at = event.place
        if at and sum(
            bool(other.place and metres_between(*at, *other.place) <= VENUE_REACH)
            for other in events
        ) * 2 > len(events):
            cards.add(f"{film_text(key, locale)} · {site}, {event.starts_at.year}")
    return cards.pop() if len(cards) == 1 else None


def _repeated_site(group: Group, kinds: set[str]) -> str | None:
    evidence: dict[str, set[str]] = {}
    sites = {}
    for picture in group.signs:
        if not picture.proves:
            continue
        for line in picture.lines:
            if site := _site(line.strip(), group.towns, kinds):
                evidence.setdefault(plain(site), set()).add(picture.asset_id)
                sites[plain(site)] = site
    if len(evidence) != 1 or len(next(iter(evidence.values()))) < 2:
        return None
    return next(iter(sites.values()))
