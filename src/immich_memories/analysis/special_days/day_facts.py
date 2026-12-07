"""What the library records about one day beyond its own pictures, and whether that day is ordinary.

The facts are read once, from the pictures a film of the day is cut from: how many, over how
many hours, at home or away, who is on them and what they are to the owner, a birth, birthday or
public holiday the library knows of, and what the activity heads saw people doing. A day's title
is written from them (`facts_title`), and they decide whether the day is kept at all.

Ordinary is the code's call, not the reader's. Asked "was this an occasion?", the day question
called a house move and trip days abroad ordinary, and kept most of a newborn year's days.
Measured on a 115-day French catalogue, the rule below dropped 9 days and no clear mistake.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from immich_memories.analysis.places.home_radius import near_home_of
from immich_memories.analysis.special_days import detection
from immich_memories.people.relationships import HOUSEHOLD_ROLES

# Fewer pictures than this on the kept day is a small day.
FEW_PICTURES = 30
# The activity heads' labels for an occasion, and the share of the day's pictures that makes one.
_CELEBRATING = frozenset({"celebration", "performing"})
_CELEBRATING_SHARE = 0.2
_CAPTIONS = 4


@dataclass(frozen=True)
class DayFacts:
    """What the title of one day is written from, and what says whether it is ordinary."""

    pictures: int
    hours: int
    near_home: bool | None
    towns: Counter[str]
    who: Counter[str]
    role_of: Mapping[str, str]
    born: Sequence[str]
    birthday: Sequence[str]
    holiday: str
    acts: Counter[str]
    said: Sequence[str]

    def is_ordinary(self) -> bool:
        """A small day at home with only the household on it, and no occasion the library knows.

        All four at once. A big day, a day away, a day with a grandparent or a friend on it, or
        a birth, birthday, public holiday or celebration is kept. A day whose place is not
        recorded is not known to be at home, so it is kept too.
        """
        return (
            self.pictures < FEW_PICTURES
            and self.near_home is True
            and not self.occasion()
            and all(self.role_of.get(name) in HOUSEHOLD_ROLES for name in self.who)
        )

    def occasion(self) -> bool:
        """Whether the library knows of an occasion on this day, or the pictures show one."""
        celebrating = sum(self.acts[label] for label in _CELEBRATING)
        return bool(
            self.born
            or self.birthday
            or self.holiday
            or celebrating >= _CELEBRATING_SHARE * max(self.pictures, 1)
        )


def birthdays_on(day: date, births: Mapping[date, Sequence[str]]) -> list[str]:
    """Who of `births` was born on this day of an earlier year."""
    return sorted(
        {
            name
            for born, names in births.items()
            if (born.month, born.day) == (day.month, day.day) and born.year < day.year
            for name in names
        }
    )


@dataclass(frozen=True)
class DayFactsReader:
    """Reads a day's facts from its pictures and what the library records beside them."""

    home: tuple[float, float] | None = None
    # Immich person id -> close family role, and close family birth dates -> who.
    roles: Mapping[str, str] = field(default_factory=dict)
    births: Mapping[date, Sequence[str]] = field(default_factory=dict)
    holidays: Mapping[date, str] = field(default_factory=dict)
    captions: Mapping[str, str] | None = None
    # Asset id -> the activity head's label.
    activities: Mapping[str, str] = field(default_factory=dict)

    def kept(self, items: list, window: tuple | None) -> list:
        """The day's pictures inside the window a film of it is cut from."""
        held = detection.window_that_holds_the_day(window or detection.event_window(items), items)
        return [a for a in items if held[0] <= a.file_created_at <= held[1]] if held else items

    def facts_of(self, day: date, kept: list) -> DayFacts:
        """The facts of a day from the pictures a film of it is cut from."""
        who, role_of = self._who(kept)
        exifs = [exif for a in kept if (exif := getattr(a, "exif_info", None))]
        located = [
            (e.latitude, e.longitude) for e in exifs if getattr(e, "latitude", None) is not None
        ]
        captions = self.captions or {}
        described = [a for a in kept if captions.get(a.id)] if captions else []
        return DayFacts(
            pictures=len(kept),
            hours=len({detection.capture_clock(a).hour for a in kept}),
            near_home=near_home_of(self.home, located),
            towns=Counter(city for e in exifs if (city := getattr(e, "city", None))),
            who=who,
            role_of=role_of,
            born=tuple(self.births.get(day, ())),
            birthday=birthdays_on(day, self.births),
            holiday=self.holidays.get(day, ""),
            acts=Counter(label for a in kept if (label := self.activities.get(a.id)))
            if self.activities
            else Counter(),
            said=tuple(
                captions[a.id] for a in detection.sample_across_day(described, count=_CAPTIONS)
            ),
        )

    def _who(self, kept: list) -> tuple[Counter[str], dict[str, str]]:
        """Who is on how many of the pictures, and the close family role of those who have one."""
        who: Counter[str] = Counter()
        role_of: dict[str, str] = {}
        for asset in kept:
            for person in getattr(asset, "people", None) or []:
                if not (name := getattr(person, "name", "")):
                    continue
                who[name] += 1
                if (role := self.roles.get(getattr(person, "id", ""))) is not None:
                    role_of[name] = role
        return who, role_of
