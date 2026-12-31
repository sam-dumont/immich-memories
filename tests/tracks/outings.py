"""Invented outings and the pictures taken on them."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from immich_memories.api.models import Asset, ExifInfo
from immich_memories.timeperiod import DateRange
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix, Pictures
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import Film
from tests.conftest import make_asset
from tests.tracks.synthetic import START, Fix, gpx, north, ride

PHONE = "Phone 1"
OFFICIAL = "Sports camera"
DAY = DateRange(datetime(2024, 6, 1), datetime(2024, 6, 1, 23, 59, 59))


def days(count: int) -> DateRange:
    """That many days, from the first of June."""
    return DateRange(datetime(2024, 6, 1), datetime(2024, 6, count, 23, 59, 59))


def out(km: float, *, day: int = 1, at_km: float = 0, kmh: float = 5, hour: float = 0) -> list[Fix]:
    """From one place to another: due north from `at_km`, on the `day`th of the film."""
    start = START + timedelta(days=day - 1, hours=hour)
    return ride(start=start, hours=km / kmh, kmh=kmh, lat=north(at_km * 1000))


def loop(km: float, **where: float) -> list[Fix]:
    """Out half the way and back to where it started."""
    there = out(km / 2, **where)
    step = there[1].time - there[0].time
    back = [Fix(there[-1].time + (i + 1) * step, f.lat, f.lon) for i, f in enumerate(there[-2::-1])]
    return there + back


_LIBRARY = ((2020, 1, 1), (2024, 6, 2))


def taken_by(cameras: Mapping[str | None, int]) -> list[Asset]:
    """A picture a day by each camera, on as many days of a year long before the film; the most used
    one also took one on the day after the film."""
    since, after = (datetime(year, month, day, 12, tzinfo=UTC) for year, month, day in _LIBRARY)
    days = [
        (camera, since + timedelta(days=n))
        for camera, count in cameras.items()
        for n in range(count)
    ]
    if cameras:
        days.append((max(cameras, key=cameras.__getitem__), after))
    return [
        make_asset(f"{str(camera).replace(' ', '-')}-{n}", file_created_at=day).model_copy(
            update={"exif_info": ExifInfo(model=camera)}
        )
        for n, (camera, day) in enumerate(days)
    ]


def keep(tracks: TrackLibrary, name: str, fixes: list[Fix], sport: str = "hiking") -> None:
    (tracks.folder / f"{name}.gpx").write_bytes(gpx(fixes, sport=sport))


def photos(
    fixes: list[Fix],
    count: int,
    *,
    name: str = "own",
    late: float = 0,
    zone: float = 0,
    placed: bool = True,
    camera: str | None = PHONE,
    person: bool = False,
) -> list[PictureFix]:
    """`count` pictures spread over the outing, by a camera whose clock is `late` seconds ahead."""
    step = (len(fixes) - 1) / (count + 1)
    taken = [fixes[round(step * (i + 1))] for i in range(count)]
    return [
        PictureFix(
            f"{name}-{f.time:%d%H%M%S}-{i}",
            f.time.timestamp() + late,
            zone,
            (f.lat, f.lon) if placed else None,
            camera,
            person,
        )
        for i, f in enumerate(taken)
    ]


def film(
    pictures: list[PictureFix],
    *,
    window: DateRange = DAY,
    trip: bool = False,
    home: tuple[float, float] | None = None,
    captions: Mapping[str, str] | None = None,
) -> Film:
    said = captions or {}
    # The phone took pictures on many days, any other camera on one morning.
    cameras = HouseholdCameras((), lambda: taken_by({PHONE: 90, OFFICIAL: 1}))
    return Film(
        (window,),
        Pictures(pictures),
        is_trip=trip,
        home=home,
        cameras=cameras,
        captions_of=lambda ids: {i: said[i] for i in ids if i in said},
    )
