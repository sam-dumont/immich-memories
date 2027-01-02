"""What a day was the occasion of, from what the library already knows, before any model reads it.

A special day needs a named occasion before it is proposed, and every kind of occasion here is
one the app already defines somewhere else:

- a birth or a birthday: the people registry's birth date for one of the owner's close family
  (`close_family_births`), on that date or its anniversary, and only when that person is
  recognised on the day's pictures (`sources.person_presence`, the people filter's own
  per-picture rule): a registry date alone is not an occasion;
- an event the day's pictures show: a stretch at one place that holds the day
  (`detection.event_window`, `detection.window_that_holds_the_day`), or a day whose located
  pictures were mostly away from home (`spent_away_from_home`, the trips' own distance).
- a recorded outing the maps count as a standout, supplied by the scan.

A day with none of these is not proposed. Trips and holidays are never occasions: the trip film
owns its dates (`detection.days_covered_by_trips`) and the holiday film its own
(`season_holiday_detectors.holiday_film_days`), and the scan never reads them.

A registry fact wins over what the pictures show.
"""

from __future__ import annotations

import collections
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from immich_memories.analysis.corpus.moment_grouping import (
    EPISODE_WINDOW_MINUTES,
    group_unfiltered_by_time_and_place,
)
from immich_memories.analysis.places.trip_detection import haversine_km
from immich_memories.analysis.sources.person_presence import people_condition, present_on_assets
from immich_memories.analysis.special_days.detection import event_window, window_that_holds_the_day
from immich_memories.people.relationships import is_close_family

OccasionKind = Literal["birth", "birthday", "event", "outing"]
# The kinds whose title the app writes itself, in any language, with no model.
NAMED_BY_THE_APP: frozenset[str] = frozenset({"birth", "birthday", "outing"})
# The parameter marking an occasion read from a film's pictures rather than its catalogue row.
OCCASION_FROM_PICTURES = "occasion_from_pictures"

# Owner, 2026-09-18: a day is kept only if a film of it can run this long.
MIN_FILM_SECONDS = 30.0
# The shape of `planning/auto_duration.py`'s diverse capacity with the episode as the unit: a
# burst of forty frames of one scene counts as four stills, and no episode fills more than thirty
# seconds on its own.
_STILLS_PER_EPISODE = 4
_SECONDS_PER_EPISODE = 30.0
_EPISODE = timedelta(minutes=EPISODE_WINDOW_MINUTES)


@dataclass(frozen=True)
class Born:
    """One of close family born on a day: their registry name and the face ids Immich knows
    them by."""

    name: str
    faces: tuple[str, ...]


@dataclass(frozen=True)
class Occasion:
    """What a day was: its kind, whose it was (a birth or a birthday), and the stretch of the
    day an event filled (None for all of it)."""

    kind: OccasionKind
    people: tuple[str, ...] = ()
    window: tuple[datetime, datetime] | None = None

    def as_record(self) -> dict[str, Any]:
        """The occasion as a catalogue row stores it; the window is the row's own."""
        record: dict[str, Any] = {"kind": self.kind}
        if self.people:
            record["people"] = list(self.people)
        return record

    @classmethod
    def from_record(cls, raw: object) -> Occasion | None:
        """The occasion a catalogue row recorded, or None for a row from before occasions (or
        one of an older scan's holidays, which are the holiday film's now)."""
        if not isinstance(raw, Mapping) or raw.get("kind") not in (*NAMED_BY_THE_APP, "event"):
            return None
        return cls(kind=raw["kind"], people=tuple(str(name) for name in raw.get("people") or ()))


def occasion_of(
    day: date,
    items: list,
    *,
    births: Mapping[date, tuple[Born, ...]],
    home: tuple[float, float] | None,
    away_km: float,
) -> Occasion | None:
    """The occasion this run of pictures was, or None when the library knows of none."""
    if born := on_the_pictures(births.get(day, ()), items):
        return Occasion("birth", people=born)
    if birthday := on_the_pictures(birthdays_on(day, births), items):
        return Occasion("birthday", people=birthday)
    if window := window_that_holds_the_day(event_window(items), items):
        return Occasion("event", window=window)
    if home is not None and spent_away_from_home(items, home, away_km):
        return Occasion("event")
    return None


def with_its_occasion(
    params: Mapping[str, Any],
    items: list,
    *,
    births: Mapping[date, tuple[Born, ...]],
    home: tuple[float, float] | None,
    away_km: float,
    scope_away_event: bool = False,
) -> dict[str, Any]:
    """A special day's parameters with what the day was the occasion of.

    A row the occasion-first scan wrote records its occasion. A row an older scan wrote, or a
    day the catalogue never held, records none, and the film read it as an ordinary day: a
    birth day was titled by its month. Its occasion is read here from the film's own pictures
    by the scan's own rule (`occasion_of`), so the film is titled as a fresh scan would title
    it, whatever age the row is. A recorded occasion is never read again, and neither is an
    event a person curated (one with an `event_id`, which no scan writes): it is an event by
    their word. An occasion read here is marked (`OCCASION_FROM_PICTURES`), since the row's
    own title was not written for it.
    """
    unread = params.get("occasion") is None is params.get("event_id")
    day = unread and params.get("day")
    if not isinstance(day, date):
        return dict(params)
    occasion = occasion_of(day, items, births=births, home=home, away_km=away_km)
    if occasion is None:
        return dict(params)
    resolved = {**params, "occasion": occasion.as_record(), OCCASION_FROM_PICTURES: True}
    # A busy stretch at home can name an event but should not swallow the rest of the day.
    if (
        scope_away_event
        and occasion.window
        and home
        and spent_away_from_home(pictures_of(occasion, items), home, away_km)
    ):
        resolved["window"] = occasion.window
    return resolved


def birthdays_on(day: date, births: Mapping[date, tuple[Born, ...]]) -> tuple[Born, ...]:
    """Close family born on this day of an earlier year."""
    return tuple(
        sorted(
            {
                person
                for born, people in births.items()
                if (born.month, born.day) == (day.month, day.day) and born.year < day.year
                for person in people
            },
            key=lambda person: (person.name, person.faces),
        )
    )


def on_the_pictures(people: tuple[Born, ...], items: list) -> tuple[str, ...]:
    """The names of these people recognised on at least one of the pictures."""
    return tuple(person.name for person in people if showing(person, items))


def showing(person: Born, items: list) -> frozenset[str]:
    """The ids of the pictures this person is recognised on."""
    condition = people_condition(person.faces, "or", None)
    return present_on_assets(items, condition) if condition is not None else frozenset()


def spent_away_from_home(items: list, home: tuple[float, float], min_km: float) -> bool:
    """Did most of the day's located pictures happen at least `min_km` from home?

    The trips' own distance (`trips.min_distance_km`): a day spent that far away is an outing
    a trip memory would have told, had it lasted long enough to be one. No coordinates at all
    is not evidence of being away.
    """
    away = at_home = 0
    for asset in items:
        far = away_from_home(asset, home, min_km)
        if far is None:
            continue
        if far:
            away += 1
        else:
            at_home += 1
    return away > at_home


def away_from_home(asset: Any, home: tuple[float, float], min_km: float) -> bool | None:
    """Whether this picture was taken away from home, or None without a location."""
    exif = getattr(asset, "exif_info", None)
    lat = getattr(exif, "latitude", None)
    lon = getattr(exif, "longitude", None)
    if lat is None or lon is None:
        return None
    return haversine_km(lat, lon, *home) >= min_km


def pictures_of(occasion: Occasion, items: list) -> list:
    """The pictures a film of this occasion is cut from: the event's stretch, or the whole run."""
    if occasion.window is None:
        return items
    start, end = occasion.window
    return [a for a in items if start <= a.file_created_at <= end]


def close_family_roles(people: Mapping[str, Any]) -> dict[str, str]:
    """Each close family member's role by Immich person id, from the people registry's context.

    The owner, and the partner, child and parent roles the owner confirmed (#1180's set,
    `is_close_family`); a relationship only derived by closure is not a confirmation.
    """
    roles: dict[str, str] = {}
    for person_id, person in people.items():
        if person.relationship_source == "owner":
            roles[person_id] = "owner"
        elif person.relationship_source == "confirmed" and is_close_family(person.relationship):
            roles[person_id] = person.relationship.removesuffix(" library owner").removesuffix(
                " of"
            )
    return roles


def close_family_births(people: Mapping[str, Any]) -> dict[date, tuple[Born, ...]]:
    """The days the owner's close family were born on, and who, from the people registry.

    The same people `close_family_roles` admits, by the birth date their registry entry holds,
    each with every face id their entry gathers. One person answers to several ids, and
    counts once.
    """
    born: dict[date, dict[str, Born]] = {}
    for person_id in close_family_roles(people):
        person = people[person_id]
        try:
            day = date.fromisoformat(str(person.birth_date or "")[:10])
        except ValueError:
            continue
        faces = tuple(person.person_ids) or (person_id,)
        born.setdefault(day, {})[person.name] = Born(person.name, faces)
    return {day: tuple(people_born.values()) for day, people_born in born.items()}


def filmable_seconds(items: list, *, still_seconds: float, clip_seconds: float) -> float:
    """What a film of this run could hold, episode by episode.

    Episodes are the editor's own 90-minute groups (`corpus.moment_grouping`, time and place), and a
    group that ran on for hours is taken 90 minutes at a time, so a day photographed steadily
    from morning to night is as many episodes as it has 90-minute stretches, and a burst is one.
    """
    total = 0.0
    for episode in _episodes(items):
        clips = sum(
            min(float(getattr(a, "duration_seconds", None) or 0.0), clip_seconds)
            for a in episode
            if getattr(a, "is_video", False)
        )
        stills = sum(1 for a in episode if not getattr(a, "is_video", False))
        total += min(_SECONDS_PER_EPISODE, min(stills, _STILLS_PER_EPISODE) * still_seconds + clips)
    return total


def stretches_of(items: Iterable) -> list[list]:
    """The day's stretches in time order: the editor's own groups by time and place
    (`corpus.moment_grouping`, at most 90 minutes of silence inside one, at one place)."""
    groups = group_unfiltered_by_time_and_place(list(items), window_minutes=EPISODE_WINDOW_MINUTES)
    return sorted(groups, key=lambda group: min(a.file_created_at for a in group))


def extent(pictures: Iterable) -> tuple[datetime, datetime]:
    """From the first of these pictures to the last."""
    taken = [a.file_created_at for a in pictures]
    return min(taken), max(taken)


def _episodes(items: Iterable) -> list[list]:
    sliced: list[list] = []
    for group in stretches_of(items):
        first = min(a.file_created_at for a in group)
        spans: dict[int, list] = collections.defaultdict(list)
        for asset in group:
            spans[(asset.file_created_at - first) // _EPISODE].append(asset)
        sliced.extend(spans.values())
    return sliced
