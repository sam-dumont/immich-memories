"""A run reads each date window from Immich once (#2711).

Discovery reads the film's windows, then the editor reads the same windows again for their
context: the same request twice, over a library that cannot change in between. A run's
client remembers what each window held; a client that never asked to remember reads fresh.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from immich_memories.api.immich import SyncImmichClient
from immich_memories.timeperiod import DateRange
from tests.immich_fakes import ImmichWire

_TAKEN = "2025-07-04T10:00:00.000Z"
_WINDOW = DateRange(datetime(2025, 7, 1, tzinfo=UTC), datetime(2025, 7, 31, 23, 59, tzinfo=UTC))
_OTHER = DateRange(datetime(2025, 8, 1, tzinfo=UTC), datetime(2025, 8, 31, 23, 59, tzinfo=UTC))


def _library():
    searches: list[dict] = []

    def serve(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        searches.append(body)
        kind = body.get("type", "IMAGE")
        item = {
            "id": f"9a1c1f0e-0000-4000-8000-00000000000{1 if kind == 'VIDEO' else 2}",
            "type": kind,
            "fileCreatedAt": _TAKEN,
            "fileModifiedAt": _TAKEN,
            "updatedAt": _TAKEN,
            "originalFileName": "IMG_0001.JPG",
        }
        return httpx.Response(200, json={"assets": {"items": [item], "nextPage": None}})

    return serve, searches


def _client(wire: ImmichWire) -> SyncImmichClient:
    client = SyncImmichClient(base_url="https://immich.test", api_key="key", api_version="v2")
    # WHY: Immich's metadata search, refusing what the real server refuses.
    client._async_client._client = httpx.AsyncClient(
        base_url="https://immich.test", transport=wire.transport
    )
    return client


def test_a_run_s_client_reads_each_window_once():
    serve, searches = _library()
    wire = ImmichWire(serve)
    with _client(wire) as client:
        client.remember_windows()
        first = (
            client.get_videos_for_date_range(_WINDOW),
            client.get_photos_for_date_range(_WINDOW),
        )
        again = (
            client.get_videos_for_date_range(_WINDOW),
            client.get_photos_for_date_range(_WINDOW),
        )
        client.get_photos_for_date_range(_OTHER)
    wire.assert_clean()

    assert [[a.id for a in kind] for kind in again] == [[a.id for a in kind] for kind in first]
    assert len(searches) == 3


def test_a_client_that_never_asked_to_remember_reads_fresh_every_time():
    serve, searches = _library()
    wire = ImmichWire(serve)
    with _client(wire) as client:
        client.get_photos_for_date_range(_WINDOW)
        client.get_photos_for_date_range(_WINDOW)
    wire.assert_clean()

    assert len(searches) == 2


def test_a_remembered_window_hands_back_a_list_the_caller_may_change():
    serve, _searches = _library()
    with _client(ImmichWire(serve)) as client:
        client.remember_windows()
        client.get_photos_for_date_range(_WINDOW).clear()

        assert len(client.get_photos_for_date_range(_WINDOW)) == 1


def _spread_library():
    """Sixty pictures twelve hours apart on three clocks, answered by instant as Immich does."""
    first = datetime(2025, 6, 20, 1, tzinfo=UTC)
    rows = []
    for n in range(60):
        taken = first + timedelta(hours=12 * n)
        clock = taken + timedelta(hours=(-11, 0, 13)[n % 3])
        rows.append(
            {
                "id": f"9a1c1f0e-0000-4000-8000-0000000000{n:02d}",
                "type": "IMAGE",
                "fileCreatedAt": taken.isoformat(),
                "localDateTime": clock.isoformat(),
                "fileModifiedAt": taken.isoformat(),
                "updatedAt": taken.isoformat(),
                "originalFileName": f"IMG_{n}.JPG",
            }
        )
    listed: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        after, before = (datetime.fromisoformat(body[k]) for k in ("takenAfter", "takenBefore"))
        items = [r for r in rows if after <= datetime.fromisoformat(r["fileCreatedAt"]) <= before]
        items.sort(key=lambda row: row["fileCreatedAt"], reverse=True)
        listed.extend(row["id"] for row in items)
        return httpx.Response(200, json={"assets": {"items": items, "nextPage": None}})

    return serve, listed


def _clock(month: int, day: int, hour: int = 0) -> datetime:
    return datetime(2025, month, day, hour)


def _instant(month: int, day: int, hour: int = 0) -> datetime:
    return datetime(2025, month, day, hour, tzinfo=UTC)


@pytest.mark.parametrize("held", [(_clock, 6, 25, 7, 10), (_instant, 6, 25, 7, 10)])
@pytest.mark.parametrize(
    "asked",
    [
        pytest.param((_clock, 6, 28, 7, 5), id="inside, by the clock"),
        pytest.param((_instant, 6, 28, 7, 5), id="inside, by the instant"),
        pytest.param((_clock, 6, 25, 7, 10), id="the same days by the clock"),
        pytest.param((_instant, 6, 25, 7, 10), id="the same days by the instant"),
        pytest.param((_clock, 6, 20, 7, 1), id="starting before"),
        pytest.param((_instant, 7, 1, 7, 18), id="ending after"),
        pytest.param((_clock, 6, 20, 7, 18), id="around it"),
        pytest.param((_instant, 7, 14, 7, 18), id="outside"),
    ],
)
def test_a_window_answered_from_another_holds_what_immich_would_list(held, asked):
    serve, _listed = _spread_library()

    def window(shape) -> DateRange:
        bound, *days = shape
        return DateRange(bound(*days[:2]), bound(*days[2:]))

    with _client(ImmichWire(serve)) as fresh:
        expected = fresh.get_photos_for_date_range(window(asked))
    with _client(ImmichWire(serve)) as client:
        client.remember_windows()
        client.get_photos_for_date_range(window(held))
        answered = client.get_photos_for_date_range(window(asked))

    assert expected
    assert answered == expected


def test_a_window_inside_one_already_read_asks_immich_nothing():
    serve, listed = _spread_library()
    with _client(ImmichWire(serve)) as client:
        client.remember_windows()
        client.get_photos_for_date_range(DateRange(_clock(6, 20), _clock(7, 20)))
        before = len(listed)

        client.get_photos_for_date_range(DateRange(_instant(6, 25), _instant(7, 5)))

    assert len(listed) == before


def test_a_window_that_sticks_out_reads_only_the_part_that_does():
    serve, listed = _spread_library()
    with _client(ImmichWire(serve)) as client:
        client.remember_windows()
        client.get_photos_for_date_range(DateRange(_instant(6, 25), _instant(7, 5)))
        listed.clear()

        client.get_photos_for_date_range(DateRange(_instant(6, 25), _instant(7, 8)))

    # Three days of two pictures, and the one on the seam.
    assert len(listed) <= 7
