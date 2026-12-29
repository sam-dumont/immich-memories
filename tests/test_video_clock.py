"""A video whose file only says UTC gets the clock of the picture taken nearest to it.

A phone video that was exported or sent on often keeps the instant and loses the zone. Immich
then shows the UTC digits as its local time, and a 18:07 video sits before a 16:30 photo.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from immich_memories.api.asset_service import AssetService
from immich_memories.api.models import AssetType
from immich_memories.api.search_service import SearchService
from immich_memories.timeperiod import DateRange

NOON = datetime(2023, 6, 10, 12, tzinfo=UTC)


def _stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def row(
    key: str, instant: datetime, hours: float = 0, zone: str | None = "UTC", kind: str = "VIDEO"
) -> dict[str, Any]:
    """An asset as Immich answers it: the clock's own digits, written with a Z."""
    return {
        "id": key,
        "type": kind,
        "fileCreatedAt": _stamp(instant),
        "fileModifiedAt": _stamp(instant),
        "updatedAt": _stamp(instant),
        "localDateTime": _stamp(instant + timedelta(hours=hours)),
        "originalFileName": f"{key}.mp4",
        "exifInfo": {"timeZone": zone},
    }


def photo(key: str, instant: datetime, hours: float, zone: str | None = "Europe/Brussels"):
    return row(key, instant, hours, zone, "IMAGE")


class Library:
    """WHY a stand-in: the Immich HTTP API. It filters on the instant and pages, as Immich does."""

    def __init__(self, *rows: dict[str, Any], page_size: int | None = None) -> None:
        self.rows = rows
        self.page_size = page_size
        self.asked: list[dict[str, Any]] = []

    async def __call__(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        if method == "GET":
            return dict(next(r for r in self.rows if path.endswith(r["id"])))
        assert json is not None
        self.asked.append(json)
        after, before = (
            datetime.fromisoformat(json[side]) if side in json else None
            for side in ("takenAfter", "takenBefore")
        )
        found = [
            dict(r)
            for r in sorted(self.rows, key=lambda r: r["fileCreatedAt"], reverse=True)
            if json.get("type") in (None, r["type"])
            and (after is None or datetime.fromisoformat(r["fileCreatedAt"]) >= after)
            and (before is None or datetime.fromisoformat(r["fileCreatedAt"]) <= before)
        ]
        size = self.page_size or json["size"]
        start = (json["page"] - 1) * size
        more = str(json["page"] + 1) if len(found) > start + size else None
        return {"assets": {"items": found[start : start + size], "nextPage": more}}


async def _videos(library: Library, **window: Any) -> dict[str, datetime]:
    result = await SearchService(library).search_metadata(asset_type=AssetType.VIDEO, **window)
    return {asset.id: asset.local_taken_at for asset in result.all_assets}


@pytest.mark.feature("selection.local-time-dates")
async def test_a_video_labelled_utc_reads_the_clock_of_the_nearest_picture():
    library = Library(
        row("video", NOON),
        photo("near", NOON + timedelta(minutes=20), 2),
        photo("far", NOON - timedelta(hours=5), 3, "Europe/Athens"),
    )

    found = await _videos(library)

    assert found["video"].isoformat() == "2023-06-10T14:00:00+02:00"
    assert found["video"] == NOON  # the instant itself never moves


@pytest.mark.parametrize(
    "neighbours",
    [
        pytest.param([], id="nobody-around"),
        pytest.param([photo("p", NOON, 0, "Atlantic/Reykjavik")], id="a-place-on-utc"),
        pytest.param([photo("p", NOON, 0, "UTC")], id="a-phone-on-utc"),
        pytest.param([photo("p", NOON + timedelta(hours=13), 2)], id="too-long-after"),
        pytest.param([photo("p", NOON, 0, None)], id="a-photo-without-a-zone"),
        pytest.param([row("p", NOON)], id="another-such-video"),
    ],
)
async def test_it_keeps_its_clock_when_no_picture_near_it_says_otherwise(neighbours):
    found = await _videos(Library(row("video", NOON), *neighbours))

    assert found["video"].isoformat() == "2023-06-10T12:00:00+00:00"


async def test_a_photo_without_a_zone_does_not_hide_the_next_one_that_has_it():
    library = Library(
        row("video", NOON),
        photo("silent", NOON, 0, None),
        photo("speaks", NOON + timedelta(hours=2), 2),
    )

    assert (await _videos(library))["video"].hour == 14


async def test_a_picture_at_a_place_on_utc_wins_from_one_further_off():
    library = Library(
        row("video", NOON),
        photo("there", NOON + timedelta(minutes=5), 0, "Atlantic/Reykjavik"),
        photo("after-the-flight", NOON + timedelta(hours=6), 2),
    )

    assert (await _videos(library))["video"].hour == 12


async def test_only_videos_that_say_utc_are_touched():
    library = Library(
        row("zoned", NOON, 9, "Asia/Tokyo"),
        row("no-zone", NOON, 0, None),
        photo("near", NOON, 2),
    )

    found = await _videos(library)

    assert (found["zoned"].hour, found["no-zone"].hour) == (21, 12)
    assert len(library.asked) == 1, "a library without such videos is asked nothing more"


async def test_the_neighbours_are_read_to_the_last_page():
    crowd = [
        photo(f"p{n}", NOON - timedelta(hours=3, minutes=n), 3, "Asia/Kuwait") for n in range(5)
    ]
    library = Library(
        row("video", NOON), *crowd, photo("near", NOON - timedelta(minutes=1), 2), page_size=2
    )

    assert (await _videos(library))["video"].hour == 14


async def test_a_picture_read_by_its_id_has_the_same_clock():
    library = Library(row("video", NOON), photo("near", NOON, 2))

    asset = await AssetService(library, "", lambda: None).get_asset("video")  # type: ignore[arg-type,return-value]

    assert asset.local_taken_at.isoformat() == "2023-06-10T14:00:00+02:00"


@pytest.mark.feature("selection.local-time-dates")
async def test_a_video_around_midnight_is_in_one_period_and_only_there():
    """00:30 on 1 July by the clock is 22:30 UTC on 30 June: July's, once."""
    library = Library(
        row("after-midnight", datetime(2023, 6, 30, 22, 30, tzinfo=UTC)),
        row("before-midnight", datetime(2023, 6, 30, 21, 30, tzinfo=UTC)),
        photo("near", datetime(2023, 6, 30, 22, 0, tzinfo=UTC), 2),
    )
    service = SearchService(library)

    async def held(first: datetime, last: datetime) -> list[str]:
        return [a.id for a in await service.get_videos_for_date_range(DateRange(first, last))]

    june = await held(datetime(2023, 6, 1), datetime(2023, 6, 30, 23, 59, 59))
    july = await held(datetime(2023, 7, 1), datetime(2023, 7, 31, 23, 59, 59))

    assert (june, july) == (["before-midnight"], ["after-midnight"])
