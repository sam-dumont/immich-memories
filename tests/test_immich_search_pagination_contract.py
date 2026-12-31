"""Every public metadata pager sends numeric JSON pages to Immich."""

import inspect
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest

from immich_memories.api.immich import ImmichAPIError, ImmichClient
from immich_memories.api.models import AssetType
from immich_memories.timeperiod import DateRange
from tests.immich_fakes import ImmichWire

SUBJECT = "6a1f0c3e-58d2-4b7a-9e41-0c2d7f8b3a15"
COMPANION = "b93d27e4-1f6a-4c08-8d5e-7a4c1e9f2b60"
ALBUM = "2c7e9b14-a3d5-4f86-b012-5e8d3c6a9f47"
OWNER = "e5b81d3a-7c29-4e60-a4f1-93d0b6c2e8a7"

WINDOW = DateRange(datetime(2030, 4, 1, tzinfo=UTC), datetime(2030, 4, 30, tzinfo=UTC))

CASES = [
    ("get_videos_for_date_range", {"date_range": WINDOW}),
    ("get_videos_for_person_and_date_range", {"person_id": SUBJECT, "date_range": WINDOW}),
    ("get_videos_for_all_persons", {"person_ids": [SUBJECT, COMPANION], "date_range": WINDOW}),
    ("get_photos_for_date_range", {"date_range": WINDOW}),
    ("get_photos_for_date_range", {"person_id": SUBJECT, "date_range": WINDOW}),
    ("get_photos_for_date_range", {"person_ids": [SUBJECT, COMPANION], "date_range": WINDOW}),
    ("get_live_photos_for_date_range", {"date_range": WINDOW}),
    ("get_live_photos_for_date_range", {"person_id": SUBJECT, "date_range": WINDOW}),
    (
        "get_live_photos_for_date_range",
        {"person_ids": [SUBJECT, COMPANION], "date_range": WINDOW},
    ),
    ("get_assets_for_date_range", {"date_range": WINDOW}),
    ("get_assets_for_person_and_date_range", {"person_id": SUBJECT, "date_range": WINDOW}),
    ("get_assets_for_any_person", {"person_ids": [SUBJECT, COMPANION], "date_range": WINDOW}),
    ("get_assets_for_album", {"album_id": ALBUM, "asset_type": AssetType.VIDEO}),
    ("get_assets_for_album", {"album_id": ALBUM, "asset_type": AssetType.IMAGE}),
    ("count_assets_with_people", {"person_ids": [SUBJECT], "owner_id": OWNER}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["v2", "v3"])
@pytest.mark.parametrize(("method", "kwargs"), CASES)
async def test_metadata_pagers_follow_string_continuations_with_numeric_requests(
    version, method, kwargs
):
    requests = []

    def serve(request):
        assert request.method == "POST" and request.url.path == "/api/search/metadata"
        payload = json.loads(request.content)
        requests.append(payload)
        page = payload["page"]
        assert 1 <= page <= 3
        asset = {
            "id": f"asset-{page}",
            "ownerId": OWNER,
            "type": payload.get("type", "IMAGE"),
            "fileCreatedAt": "2030-04-01T00:00:00Z",
            "fileModifiedAt": "2030-04-01T00:00:00Z",
            "updatedAt": "2030-04-01T00:00:00Z",
            "livePhotoVideoId": f"motion-{page}",
        }
        return httpx.Response(
            200,
            json={
                "assets": {
                    # An empty intermediate page must not discard the continuation.
                    "items": [] if page == 2 else [asset],
                    "nextPage": str(page + 1) if page < 3 else None,
                }
            },
        )

    # WHY: the Immich HTTP boundary; the wire refuses a page, size or id Immich would refuse.
    wire = ImmichWire(serve)
    client = ImmichClient("https://immich.test", "synthetic-key", api_version=version)
    client._client = httpx.AsyncClient(base_url="https://immich.test", transport=wire.transport)
    async with client:
        reader = client.search if method == "count_assets_with_people" else client
        pending = getattr(reader, method)(**kwargs)
        result = (
            [asset async for asset in pending] if inspect.isasyncgen(pending) else await pending
        )
    if method == "count_assets_with_people":
        assert result == 2
    else:
        assert {asset.id for asset in result} == {"asset-1", "asset-3"}
    wire.assert_clean()
    traversals = len(kwargs.get("person_ids", [])) or 1
    assert [body["page"] for body in requests] == [1, 2, 3] * traversals


@asynccontextmanager
async def _pages(*responses):
    requests = []

    def serve(request):
        requests.append(json.loads(request.content))
        return responses[len(requests) - 1]

    # WHY: Immich can jump a page number, return an empty page or refuse a later one.
    wire = ImmichWire(serve)
    client = ImmichClient("https://immich.test", "synthetic-key", api_version="v3")
    client._client = httpx.AsyncClient(base_url="https://immich.test", transport=wire.transport)
    async with client:
        yield client, requests
    wire.assert_clean()


def _page(*days, following=None):
    """One photo per day, with motion on odd days."""
    items = []
    for day in days:
        created = f"2030-04-{day:02d}T00:00:00Z"
        items.append(
            {
                "id": f"asset-{day}",
                "ownerId": OWNER,
                "type": "IMAGE",
                "fileCreatedAt": created,
                "fileModifiedAt": created,
                "updatedAt": created,
                "livePhotoVideoId": f"motion-{day}" if day % 2 else None,
            }
        )
    return httpx.Response(200, json={"assets": {"items": items, "nextPage": following}})


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_assets_for_date_range", "get_photos_for_date_range"])
async def test_a_failed_second_page_never_returns_a_partial_library(method):
    progress = []
    refused = httpx.Response(403, json={"message": "Forbidden"})
    async with _pages(_page(1, following="2"), refused) as (client, requests):
        with pytest.raises(ImmichAPIError) as error:
            await getattr(client, method)(WINDOW, lambda n, total: progress.append((n, total)))
    assert error.value.status_code == 403
    assert [body["page"] for body in requests] == [1, 2]
    assert progress == [(1, None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "expected", "counts"),
    [
        ("get_assets_for_date_range", [1, 2, 3, 4], [2, 4]),
        ("get_live_photos_for_date_range", [1, 3], [1, 2]),
    ],
)
async def test_date_search_counts_only_kept_photos_and_sorts_oldest_first(method, expected, counts):
    progress = []
    async with _pages(_page(4, 3, following="7"), _page(2, 1)) as (client, requests):
        result = await getattr(client, method)(WINDOW, lambda n, _: progress.append(n))
    assert [asset.id for asset in result] == [f"asset-{day}" for day in expected]
    assert progress == counts
    assert [(body["page"], body["size"]) for body in requests] == [(1, 100), (2, 100)]


@pytest.mark.asyncio
async def test_album_counts_the_page_before_trimming_to_the_newest_photos():
    progress = []
    async with _pages(_page(4, 3, following="2"), _page(2, 1, following="3")) as (client, requests):
        result = await client.get_assets_for_album(
            ALBUM,
            asset_type=AssetType.IMAGE,
            limit=3,
            progress_callback=lambda n, _: progress.append(n),
        )
    assert [asset.id for asset in result] == ["asset-4", "asset-3", "asset-2"]
    assert progress == [2, 4]
    assert [(body["page"], body["size"]) for body in requests] == [(1, 1000), (2, 1000)]


@pytest.mark.asyncio
async def test_owner_count_uses_the_returned_page_number_and_counts_each_asset_once():
    async with _pages(_page(4, 3, following="7"), _page(3, 2)) as (client, requests):
        assert await client.search.count_assets_with_people([SUBJECT], owner_id=OWNER) == 3
    assert [(body["page"], body["size"]) for body in requests] == [(1, 1000), (7, 1000)]


@pytest.mark.asyncio
async def test_no_people_to_search_for_needs_no_page():
    async with _pages() as (client, requests):
        assert await client.get_assets_for_any_person([], WINDOW) == []
        assert await client.get_videos_for_all_persons([], WINDOW) == []
    assert requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [(), (2, 1)])
async def test_a_single_page_reports_progress_even_when_empty(days):
    progress = []
    async with _pages(_page(*days)) as (client, requests):
        result = await client.get_assets_for_person_and_date_range(
            SUBJECT, WINDOW, lambda n, total: progress.append((n, total))
        )
    assert [item.id for item in result] == [f"asset-{day}" for day in sorted(days)]
    assert progress == [(len(days), None)]
    assert len(requests) == 1
    assert requests[0]["personIds"] == [SUBJECT]
    assert "type" not in requests[0]
