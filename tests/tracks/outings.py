"""Invented outings and the pictures taken on them."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta

from immich_memories.timeperiod import DateRange
from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix, Pictures
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import Film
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
    # The phone took pictures all year, any other camera on one morning.
    cameras = HouseholdCameras(lambda camera, enough: enough if camera == PHONE else 1)
    return Film(
        (window,),
        Pictures(pictures),
        is_trip=trip,
        home=home,
        cameras=cameras,
        captions_of=lambda ids: {i: said[i] for i in ids if i in said},
    )
