"""The store's side of events: each one once, its pictures, and how often a search may be asked."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

import sqlalchemy as sa

from immich_memories.db import Store, now_db
from immich_memories.db.tables import (
    finding_pictures,
    findings,
    search_limits,
)
from immich_memories.db.upsert import upsert

Status = Literal["proven", "question", "nothing"]
Source = Literal["signs", "search", "another_year", "owner"]
# Revisit unsettled outings when the local sign reader changes.
READER = 2
_EVENT = "event"
# Two outings that overlap in time and are this near each other are one: a long ride's pictures
# have their middle elsewhere when a film holds only some of them.
_SAME_OUTING_DEGREES = 0.3
# A festival's other days: next to the one that is known, on the same ground.
_FESTIVAL_DAYS = timedelta(days=3)
_SAME_GROUND_DEGREES = 0.03
_FESTIVALS = ("festival", "carnaval", "carnival", "karneval", "kermesse", "kirmes")
# An answer is asked for again when results have had time to appear, then rarely, then never.
_RECENT = timedelta(days=60)
_AGAIN_WHEN_RECENT = timedelta(weeks=4)
_AGAIN_LATER = timedelta(days=365)
_SEARCHES_IN_ALL = 3
_OUTINGS_A_DAY = 20


@dataclass(frozen=True)
class Event:
    """One happening, and what is known of its name."""

    starts_at: datetime
    ends_at: datetime
    name: str | None = None
    status: Status = "nothing"
    source: Source | None = None
    choices: tuple[str, ...] = ()
    page: str | None = None
    provider: str | None = None
    searched_at: datetime | None = None
    searches: int = 0
    # The day, towns and sign words a search was given: new ones are a reason to ask again.
    asked_about: Mapping[str, object] = field(default_factory=dict)
    place: tuple[float, float] | None = None
    id: str = field(default_factory=lambda: uuid4().hex)

    @property
    def shown(self) -> str | None:
        """The name a film may show."""
        return self.name if self.status == "proven" else None

    def owes_a_search(self, about: Mapping[str, object], now: datetime) -> bool:
        """Whether a search is due. A name that stands is never checked again, and the same
        question that found nothing waits weeks, then a year, then is left alone."""
        if self.source == "owner" or self.status == "proven":
            return False
        if self.searched_at is None or _is_new(about, self.asked_about):
            return True
        if self.searches >= _SEARCHES_IN_ALL:
            return False
        was_recent = self.searches == 1 and self.searched_at - self.ends_at <= _RECENT
        return now - self.searched_at >= (_AGAIN_WHEN_RECENT if was_recent else _AGAIN_LATER)


def _is_new(about: Mapping[str, object], before: Mapping[str, object]) -> bool:
    """Whether this asks what the last search did not: another day, none of its towns, or sign
    words it lacked. A film with fewer of the pictures says less, which is nothing new."""
    towns, signs = (set(_texts(about, key)) for key in ("towns", "signs"))
    return (
        about.get("day") != before.get("day")
        or not towns & set(_texts(before, "towns"))
        or not signs <= set(_texts(before, "signs"))
    )


def _texts(about: Mapping[str, object], key: str) -> list[str]:
    said = about.get(key)
    return [str(text) for text in said] if isinstance(said, list) else []


def event_of(
    store: Store,
    asset_ids: Collection[str],
    span: tuple[datetime, datetime],
    place: tuple[float, float] | None,
) -> Event | None:
    """The event these pictures belong to, or the one that was there and then."""
    known = events_by_picture(store, asset_ids)
    held = Counter(event.id for event in known.values())
    if held:
        most = min(held, key=lambda event_id: (-held[event_id], event_id))
        return next(event for event in known.values() if event.id == most)
    with store.connect() as connection:
        rows = connection.execute(
            sa.select(findings)
            .where(
                findings.c.kind == _EVENT,
                findings.c.starts_at <= span[1],
                findings.c.ends_at >= span[0],
            )
            .order_by(findings.c.starts_at, findings.c.id)
        ).all()
    return next(
        (
            event
            for event in map(_event, rows)
            if place is None
            or event.place is None
            or _near(place, event.place, _SAME_OUTING_DEGREES)
        ),
        None,
    )


def festival_around(
    store: Store, span: tuple[datetime, datetime], place: tuple[float, float] | None
) -> Event | None:
    """A named festival these pictures are another day of. A race is not carried to the next day:
    the walk after it is a walk."""
    for event in named_events(store):
        if place is None or event.place is None or event.name is None:
            continue
        beside = event.starts_at - _FESTIVAL_DAYS <= span[1] and (
            span[0] <= event.ends_at + _FESTIVAL_DAYS
        )
        a_festival = any(word in event.name.casefold() for word in _FESTIVALS)
        if beside and a_festival and _near(place, event.place, _SAME_GROUND_DEGREES):
            return event
    return None


def _near(one: tuple[float, float], other: tuple[float, float], degrees: float) -> bool:
    return all(abs(a - b) <= degrees for a, b in zip(one, other, strict=True))


def named_events(store: Store) -> list[Event]:
    """Every event whose name stands, the owner's included."""
    with store.connect() as connection:
        rows = connection.execute(
            sa.select(findings)
            .where(
                findings.c.kind == _EVENT,
                findings.c.status == "proven",
                findings.c.name.is_not(None),
            )
            .order_by(findings.c.starts_at)
        ).all()
    return [_event(row) for row in rows]


def events_by_picture(store: Store, asset_ids: Iterable[str]) -> dict[str, Event]:
    """The event each of these pictures belongs to. What titles, captions, a route map or a
    search for "all pictures of that race" read; nothing is worked out here."""
    columns = finding_pictures.c
    wanted = sorted(set(asset_ids))
    found: dict[str, Event] = {}
    with store.connect() as connection:
        for start in range(0, len(wanted), 500):
            rows = connection.execute(
                sa.select(columns.asset_id.label("picture"), findings)
                .join(findings, findings.c.id == columns.finding_id)
                .where(
                    columns.asset_id.in_(wanted[start : start + 500]),
                    columns.removed.is_(False),
                    findings.c.kind == _EVENT,
                )
            )
            found.update({row.picture: _event(row) for row in rows})
    return found


def keep_event(store: Store, event: Event) -> Event:
    """Writes what a run found, unless the owner has spoken; returns what now stands."""
    with store.begin() as connection:
        row = connection.execute(
            sa.select(findings).where(findings.c.id == event.id, findings.c.source == "owner")
        ).one_or_none()
        if row is not None:
            return _event(row)
        upsert(connection, findings, [_row(event)], keys=("id",))
    return event


def join(
    store: Store, event: Event, asset_ids: Iterable[str], span: tuple[datetime, datetime]
) -> Event:
    """Files an outing's pictures under its event, whatever they were filed under before. One
    the owner took out stays out."""
    ids = list(asset_ids)
    rows = [{"finding_id": event.id, "asset_id": asset_id, "removed": False} for asset_id in ids]
    columns = finding_pictures.c
    wider = replace(
        event,
        starts_at=min(event.starts_at, span[0]),
        ends_at=max(event.ends_at, span[1]),
    )
    with store.begin() as connection:
        connection.execute(
            sa.update(findings)
            .where(findings.c.id == event.id)
            .values(starts_at=wider.starts_at, ends_at=wider.ends_at)
        )
        connection.execute(
            sa.delete(finding_pictures).where(
                columns.asset_id.in_(ids),
                columns.finding_id != event.id,
                columns.removed.is_(False),
            )
        )
        upsert(connection, finding_pictures, rows, keys=("finding_id", "asset_id"), update=())
    return wider


def take_out(store: Store, event_id: str, asset_id: str) -> None:
    """The owner says this picture is not of that event."""
    row = {"finding_id": event_id, "asset_id": asset_id, "removed": True}
    with store.begin() as connection:
        upsert(connection, finding_pictures, [row], keys=("finding_id", "asset_id"))


def name_by_owner(
    store: Store,
    event: Event,
    name: str | None,
    asset_ids: Collection[str],
    span: tuple[datetime, datetime],
) -> Event:
    """The owner's word on these pictures: their event's name, or None for no event. It outlasts
    every run, and a journey's days become one event."""
    name = " ".join((name or "").split()) or None
    said = replace(
        event, name=name, source="owner", status="proven" if name else "nothing", choices=()
    )
    with store.begin() as connection:
        upsert(connection, findings, [_row(said)], keys=("id",))
    return join(store, said, asset_ids, span)


def forget_event(store: Store, event_id: str) -> None:
    """Drops an event and the owner's word on it: the next film works it out again."""
    with store.begin() as connection:
        connection.execute(
            sa.delete(finding_pictures).where(finding_pictures.c.finding_id == event_id)
        )
        connection.execute(sa.delete(findings).where(findings.c.id == event_id))


def may_search(store: Store, provider: str, now: datetime) -> bool:
    """Whether this provider may be asked about one more outing today; counts it when it may."""
    today = now.date().isoformat()
    with store.begin() as connection:
        row = connection.execute(
            sa.select(search_limits).where(search_limits.c.provider == provider)
        ).one_or_none()
        if row is not None and row.paused_until is not None and row.paused_until > now:
            return False
        asked = row.asked if row is not None and row.day == today else 0
        if asked >= _OUTINGS_A_DAY:
            return False
        limits = {"provider": provider, "paused_until": None, "day": today, "asked": asked + 1}
        upsert(connection, search_limits, [limits], keys=("provider",))
    return True


def pause(store: Store, provider: str, until: datetime) -> None:
    """Asks this provider nothing before `until`, whichever run or process comes next."""
    with store.begin() as connection:
        connection.execute(
            sa.update(search_limits)
            .where(search_limits.c.provider == provider)
            .values(paused_until=until)
        )


def _row(event: Event) -> dict[str, object]:
    latitude, longitude = event.place or (None, None)
    return {
        "id": event.id,
        "kind": _EVENT,
        "name": event.name,
        "status": event.status,
        "source": event.source,
        "choices": list(event.choices),
        "page": event.page,
        "provider": event.provider,
        "searched_at": event.searched_at,
        "searches": event.searches,
        "asked_about": dict(event.asked_about),
        "starts_at": event.starts_at,
        "ends_at": event.ends_at,
        "latitude": latitude,
        "longitude": longitude,
        "found_at": now_db(),
    }


def _event(row: sa.Row) -> Event:
    has_place = row.latitude is not None and row.longitude is not None
    return Event(
        id=row.id,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        name=row.name,
        status=row.status,
        source=row.source,
        choices=tuple(row.choices),
        page=row.page,
        provider=row.provider,
        searched_at=row.searched_at,
        searches=row.searches,
        asked_about=dict(row.asked_about),
        place=(row.latitude, row.longitude) if has_place else None,
    )
