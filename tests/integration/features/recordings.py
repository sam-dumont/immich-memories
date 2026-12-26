"""Recordings laid over the fixture library, put into a home's folder of track files."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from tests.e2e.fake_library import ALL_PICTURES, LIBRARY, OWNER, TRIP_DAYS, Picture
from tests.features.cli_harness import UserHome
from tests.tracks.synthetic import Fix, gpx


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
_RACE_METRES = 21_150.0
# What the photographers caught, and the minute of the race it was at.
_CAUGHT = (
    (-12.0, "a runner tying their shoes"),
    (0.0, "a runner at the start line"),
    (9.0, "a runner with a race number on the shirt"),
    *((20.0 + 10 * number, "a runner on the road") for number in range(9)),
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
# The one the runner liked best, from before the start: a shot of the film, which stays one.
_STARRED = 0


def _on_the_course(minute: float) -> Fix:
    """Where the runner is: on three quarters of a circle, at an even pace."""
    turn = 1.5 * math.pi
    radius = _RACE_METRES / turn
    turned = turn * min(1.0, max(0.0, minute / _RACE_MINUTES))
    north, east = radius * math.sin(turned), radius * (1 - math.cos(turned))
    return Fix(
        _RACE_START + timedelta(minutes=minute),
        _RACE_PLACE.latitude + north / 111_195,
        _RACE_PLACE.longitude + east / (111_195 * math.cos(math.radians(_RACE_PLACE.latitude))),
    )


def race_files() -> dict[str, bytes]:
    fixes = [_on_the_course(minute) for minute in range(_RACE_MINUTES + 1)]
    return {"private-race.gpx": gpx(fixes, sport="running")}


def race_pictures() -> tuple[Picture, ...]:
    """The runner on the course, by an event's photographer: a camera the household never used."""
    people = [
        p
        for p in LIBRARY
        # Wide ones: an upright photo would share its screen with another in the film.
        if p.asset_id.startswith("cast-") and p.kind == "still" and p.width > p.height
    ]
    apart = people[:: len(people) // len(_CAUGHT)]
    pictures = []
    for number, ((minute, caption), source) in enumerate(zip(_CAUGHT, apart, strict=False)):
        at = _on_the_course(minute)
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
    """A position every minute from stop to stop."""
    fixes = [stops[0]]
    for last, stop in pairwise(stops):
        steps = max(1, round((stop.time - last.time).total_seconds() / 60))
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
