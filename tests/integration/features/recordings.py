"""Recordings laid over the fixture library, put into a home's folder of track files."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from PIL import Image

from immich_memories.titles.map_colours import NO_TILES_GROUND
from immich_memories.titles.map_look import BLUE
from immich_memories.titles.map_paper import on_paper
from tests.e2e.fake_library import ALL_PICTURES, LIBRARY, OWNER, TRIP_DAYS, Picture
from tests.features.cli_harness import UserHome
from tests.tracks.synthetic import Fix, gpx

# What a trip's map stands on when no tile can be had, on the app's paper.
GROUND_WITHOUT_TILES = on_paper(Image.new("RGB", (64, 64), NO_TILES_GROUND), BLUE).getpixel(
    (32, 32)
)


def put(home: UserHome, files: dict[str, bytes]) -> Iterator[UserHome]:
    """The home with these files in its folder, for as long as the test runs."""
    lay(home, files)
    yield home
    for name in files:
        (_folder(home) / name).unlink()


def lay(home: UserHome, files: dict[str, bytes]) -> None:
    _folder(home).mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (_folder(home) / name).write_bytes(content)


def _folder(home: UserHome) -> Path:
    return home.root / ".immich-memories" / "tracks"


# Two days of the trip far apart, with many pictures each: outings of a holiday, no journey.
HIGHLIGHT_DAYS = ("2025-07-21", "2025-07-28")

# A half marathon on a quiet day of the trip, run by the library's owner.
RACE_DAY = "2025-07-19"
_RACE_PLACE = next(p.place for p in LIBRARY if p.day == RACE_DAY and p.place is not None)
_RACE_START = datetime(2025, 7, 19, 7, tzinfo=UTC)
_RACE_MINUTES = 120
RACE_METRES = 21_150.0
# What the photographers caught, and the minute of the race it was at: enough for a film of a
# minute and more, for a shorter one has no time for a map.
_CAUGHT = (
    (-12.0, "a runner tying their shoes"),
    (0.0, "a runner at the start line"),
    (9.0, "a runner with a race number on the shirt"),
    (15.0, "a runner on a bridge over the river"),
    (20.0, "a runner on the road between two fields"),
    (25.0, "a runner passing a church"),
    (30.0, "a runner at a table with cups of water"),
    (35.0, "a runner in a group of runners"),
    (40.0, "a runner on a forest path"),
    (45.0, "a runner waving at the camera"),
    (50.0, "a runner beside a row of trees"),
    (55.0, "a runner in a village street"),
    (60.0, "a runner under a banner"),
    (65.0, "a runner next to a brass band"),
    (70.0, "a runner on a gravel track"),
    (75.0, "a runner passing a windmill"),
    (80.0, "a runner with a raised thumb"),
    (85.0, "a runner on a climb"),
    (90.0, "a runner beside a canal"),
    (95.0, "a runner drinking from a cup"),
    (100.0, "a runner in front of people who clap"),
    (105.0, "a runner on a market square"),
    (110.0, "a runner on the last straight"),
    (120.0, "a runner crossing the finish line"),
    (126.0, "a runner holding a medal"),
)
# WHY: captions come from a vision model, which a hermetic run doesn't have.
CAPTIONED = """
import immich_memories.tracks.film as _film
from tests.integration.features.recordings import race_pictures as _race_pictures

_said = {picture.asset_id: picture.caption for picture in _race_pictures()}
_film._captions = lambda _config, asked: {key: _said[key] for key in asked if key in _said}
"""
# WHY: the ground of a route map comes from public hosts. These answer in their place: a country of
# woods and fields, 400 metres up.
GROUND_FROM_HERE = """
from immich_memories.route_map import country as _country
from tests.route_map.test_sources import World as _World
from tests.route_map.test_sources import _store as _ground

_hosts = _World()
_country.GroundStore = lambda folder: _ground(folder, _hosts)
"""
# The one the runner liked best, from before the start: a shot of the film, which stays one.
_STARRED = 0


def _on_the_course(minute: float, turn: float = 1.5 * math.pi) -> Fix:
    """Where the runner is: on three quarters of a circle or on all of it, at an even pace."""
    radius = RACE_METRES / turn
    turned = turn * min(1.0, max(0.0, minute / _RACE_MINUTES))
    north, east = radius * math.sin(turned), radius * (1 - math.cos(turned))
    return Fix(
        _RACE_START + timedelta(minutes=minute),
        _RACE_PLACE.latitude + north / 111_195,
        _RACE_PLACE.longitude + east / (111_195 * math.cos(math.radians(_RACE_PLACE.latitude))),
    )


def race_files(
    sport: str = "running", *, round_trip: bool = False, sensors: bool = False
) -> dict[str, bytes]:
    """As a phone writes it: positions every seven seconds, and no total of its own."""
    turn = (2.0 if round_trip else 1.5) * math.pi
    fixes = [_on_the_course(at * 7 / 60, turn) for at in range(_RACE_MINUTES * 60 // 7 + 1)]
    if sensors:
        # The synthetic race is flat and evenly paced. Both graphs then come from the watch.
        fixes = [
            replace(
                fix,
                watts=round(220 + 75 * math.sin(n / 23)),
                bpm=round(145 + 22 * math.sin(n / 39)),
            )
            for n, fix in enumerate(fixes)
        ]
    return {"private-race.gpx": gpx(fixes, sport=sport)}


def stones_on_the_course(starts: float, ends: float) -> dict[str, object]:
    """A server's answer that knows one road of raw stones: the course between two minutes of it."""
    corners = [_on_the_course(starts + n * (ends - starts) / 60) for n in range(61)]
    way = {
        "type": "way",
        "tags": {"highway": "unclassified", "surface": "unhewn_cobblestone"},
        "geometry": [{"lat": fix.lat, "lon": fix.lon} for fix in corners],
    }
    return {"elements": [way]}


def race_pictures(*, round_trip: bool = False, within: float = 1.0) -> tuple[Picture, ...]:
    """The runner on the course, by an event's photographer: a camera the household never used.

    All of them `within` a share of the race: nobody took any after it.
    """
    people = [
        p
        for p in LIBRARY
        # Wide ones: an upright photo would share its screen with another in the film.
        if p.asset_id.startswith("cast-") and p.kind == "still" and p.width > p.height
    ]
    apart = people[:: len(people) // len(_CAUGHT)]
    pictures = []
    for number, ((minute, caption), source) in enumerate(zip(_CAUGHT, apart, strict=False)):
        at = _on_the_course(minute * within, (2.0 if round_trip else 1.5) * math.pi)
        pictures.append(
            replace(
                source,
                asset_id=f"race-{number:02}",
                source_id=source.asset_id,
                filename=f"RACE_{number:04}.jpg",
                taken_at=at.time.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                caption=caption,
                scene=f"race-{number:02}",
                place=replace(_RACE_PLACE, latitude=at.lat, longitude=at.lon),
                zone=_RACE_PLACE.zone,
                people=(OWNER,),
                faces=(),
                story_key=None,
                drop_reason=None,
                is_favorite=number == _STARRED,
                camera="Photographer One",
            )
        )
    return tuple(pictures)


def commute_files() -> dict[str, bytes]:
    """The same ride of 22 km every weekday of the month, over and over."""
    files = {}
    for day in range(1, 31):
        start = datetime(2025, 7, day, 5, tzinfo=UTC)
        if start.weekday() < 5:
            fixes = [
                Fix(start + timedelta(minutes=n), _RACE_PLACE.latitude + n * 0.0033, 0.0)
                for n in range(61)
            ]
            files[f"private-commute-{day}.gpx"] = gpx(fixes, sport="cycling")
    return files


def highlight_files() -> dict[str, bytes]:
    """Recordings of two days of the holiday, past the places photographed on them."""
    return {
        f"private-outing-{day}.gpx": gpx(_joined_up(fixes), sport="cycling")
        for day, fixes in _photographed().items()
        if day.isoformat() in HIGHLIGHT_DAYS
    }


def journey_files() -> dict[str, bytes]:
    """Recordings that pass every place the trip was photographed at, a file a day."""
    days = [fixes for fixes in _photographed().values() if len(fixes) > 1]
    # Each day starts where the one before ended, as a journey does.
    files = {}
    for number, fixes in enumerate(days):
        if number:
            slept = days[number - 1][-1]
            fixes = [replace(slept, time=fixes[0].time - timedelta(hours=1)), *fixes]
        files[f"private-day-{number}.gpx"] = gpx(_joined_up(fixes), sport="cycling")
    return files


def course_of(files: dict[str, bytes]) -> dict[str, list[tuple[float, float]]]:
    """Where the recordings go, by day, read from the files as anybody could."""
    days: dict[str, list[tuple[float, float]]] = {}
    for content in files.values():
        text = content.decode()
        points = re.findall(r'lat="([-\d.]+)" lon="([-\d.]+)"', text)
        day = re.findall(r"<time>(\d{4}-\d\d-\d\d)", text)[-1]
        days[day] = [(float(lat), float(lon)) for lat, lon in points]
    return days


def _photographed() -> dict[date, list[Fix]]:
    """When and where the trip's pictures were taken, by day."""
    stops: dict[datetime, Fix] = {}
    for p in ALL_PICTURES:
        if p.place is not None and TRIP_DAYS[0] <= p.day <= TRIP_DAYS[1]:
            at = datetime.fromisoformat(p.taken_at.replace("Z", "+00:00"))
            stops[at] = Fix(at, p.place.latitude, p.place.longitude)
    by_day: dict[date, list[Fix]] = {}
    for at in sorted(stops):
        by_day.setdefault(at.date(), []).append(stops[at])
    return by_day


def _joined_up(stops: list[Fix]) -> list[Fix]:
    """A position every 20 seconds from stop to stop: any further apart, and the way has holes."""
    fixes = [stops[0]]
    for last, stop in pairwise(stops):
        steps = max(1, round((stop.time - last.time).total_seconds() / 20))
        for step in range(1, steps + 1):
            share = step / steps
            fixes.append(
                Fix(
                    last.time + share * (stop.time - last.time),
                    last.lat + share * (stop.lat - last.lat),
                    last.lon + share * (stop.lon - last.lon),
                )
            )
    return fixes
