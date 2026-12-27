"""The clock of a video whose file only says UTC, read from the pictures taken around it.

A QuickTime or MP4 file keeps its time in UTC. A camera adds its zone beside it, and an export or
a messaging app drops that again. Immich then has nothing but UTC to show as the local time, so
such a video sits hours too early among the photos of its own afternoon, or on the day before.

The instant in the file is right; only the zone is missing. The nearest picture that has one
gives it. Immich's answer is corrected here, as it comes in, so that everything after it reads
one kind of local time.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

# Up to here the nearest picture's zone was right for 99 in 100 or more; further away it falls
# off, because people travel overnight.
_NEAR = timedelta(hours=12)
_QUARTER_HOUR = timedelta(minutes=15)
_PAGE = 1000

RequestFn = Callable[..., Awaitable[Any]]
Row = dict[str, Any]


async def with_clocks_set(request: RequestFn, rows: list[Any]) -> list[Any]:
    """Immich's `rows`, with the local time of each zoneless video on its neighbours' clock."""
    adrift = {n: taken for n, row in enumerate(rows) if (taken := _instant_without_zone(row))}
    if not adrift:
        return rows
    clocks = await _clocks_around(request, sorted(adrift.values()))
    corrected = [*rows]
    for n, taken in adrift.items():
        near = [clock for clock in clocks if abs(clock[0] - taken) <= _NEAR]
        if near:
            _, offset = min(near, key=lambda clock: abs(clock[0] - taken))
            corrected[n] = rows[n] | {"localDateTime": (taken + offset).isoformat()}
    return corrected


async def with_page_clocks_set(request: RequestFn, page: Row) -> Row:
    """One page of a metadata search, with `with_clocks_set` applied to its pictures."""
    found = page.get("assets")
    if not isinstance(found, dict) or not isinstance(rows := found.get("items"), list):
        return page
    return page | {"assets": found | {"items": await with_clocks_set(request, rows)}}


async def _clocks_around(
    request: RequestFn, instants: list[datetime]
) -> list[tuple[datetime, timedelta]]:
    """The instant and UTC offset of every picture near one of `instants` that knows its zone."""
    clocks = []
    for start, end in _windows(instants):
        page: int | None = 1
        while page is not None:
            asked = {
                "page": page,
                "size": _PAGE,
                "withExif": True,
                "takenAfter": start.isoformat(),
                "takenBefore": end.isoformat(),
            }
            found = (await request("POST", "/search/metadata", json=asked)).get("assets") or {}
            clocks += [clock for row in found.get("items") or () if (clock := _clock(row))]
            page = int(following) if (following := found.get("nextPage")) else None
    return clocks


def _windows(instants: list[datetime]) -> list[tuple[datetime, datetime]]:
    """The stretches of time to read around these, joined where they overlap."""
    windows: list[tuple[datetime, datetime]] = []
    for instant in instants:
        start, end = instant - _NEAR, instant + _NEAR
        if windows and start <= windows[-1][1]:
            start = windows.pop()[0]
        windows.append((start, end))
    return windows


def _instant_without_zone(row: Any) -> datetime | None:
    """When this video was taken, if UTC is all its file says; None for every other picture."""
    if not isinstance(row, dict) or row.get("type") != "VIDEO" or _zone(row) != "UTC":
        return None
    taken, local = _time(row.get("fileCreatedAt")), _time(row.get("localDateTime"))
    return taken if taken is not None and taken == local else None


def _clock(row: Row) -> tuple[datetime, timedelta] | None:
    """A picture's instant and its zone's offset, or None when it doesn't know its zone."""
    if not _zone(row) or _instant_without_zone(row) is not None:
        return None
    taken, local = _time(row.get("fileCreatedAt")), _time(row.get("localDateTime"))
    if taken is None or local is None:
        return None
    offset = _QUARTER_HOUR * round((local - taken) / _QUARTER_HOUR)
    return (taken, offset) if abs(offset) < timedelta(days=1) else None


def _zone(row: Row) -> str | None:
    return (row.get("exifInfo") or {}).get("timeZone")


def _time(value: Any) -> datetime | None:
    """A time as Immich writes it; it labels the local one UTC too, so the digits compare."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=UTC)
    except ValueError:
        return None
