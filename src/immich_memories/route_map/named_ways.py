"""The passes, mountains, resorts, climbs, cobbled sectors and circuits that have a name, out of a
file that ships with the app (Wikidata, CC0; `scripts/build_named_ways.py` remakes it). Nothing is
asked of anybody.

A name says that its place lies on the way. Whether somebody rode up it is for the heights to say
(`climbs.py`).
"""

from __future__ import annotations

import lzma
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np

from immich_memories.route_map.course import Course, Plane
from immich_memories.tracks.line import Line

__all__ = ["ON_IT", "Passed", "hardest_of", "passed_on", "sectors_on"]

_FILE = Path(__file__).parent / "bundled_places" / "named_ways.tsv.xz"
# Metres from the way that a point on it may be: a road is wide and neither point is exact.
ON_IT = 120.0
# The point of a pass or a mountain can be this far from the road over it, when the heights agree.
_NEAR_THE_TOP = 300.0
# A resort and a circuit are as wide as this around their point.
VENUE_REACH = 3_000.0
_WIDE = {"resort": 1_000.0, "circuit": VENUE_REACH}
# Metres between two sectors: any nearer and one of them is another road.
_ONE_SPOT = 300.0
# Metres along the way from a place before coming to it is another time.
_AGAIN = 1_000.0
# Many points are only known to the minute of a degree: how far off that can be.
_A_MINUTE = 1_850.0
# Metres before and after a point that say how it was ridden.
_ABOUT = 500.0
# Degrees around the way to look in, a little more than that anywhere people go.
_AROUND = 0.04


class Passed(NamedTuple):
    """Something with a name that lies on the way: a "pass", a "climb", "cobbles", or
    several, or a "mountain", a "resort" or a "circuit" and nothing else."""

    kinds: frozenset[str]
    name: str
    along: float
    # Metres above the sea, where that is known; of a circuit the metres of its lap.
    height: float | None
    # Metres from the way, and whether its point is only known to the minute of a degree.
    away: float = 0.0
    rough: bool = False
    # Public coverage (Wikidata sitelinks) and the length of a cobbled sector, when known.
    links: int = 0
    metres: int = 0
    # The stretch actually followed. The published length above is only for ranking.
    span: tuple[float, float] | None = None


def passed_on(course: Course, lines: Sequence[Line], locale: str) -> list[Passed]:
    """All that the way goes over, in the order it comes to them."""
    plane = Plane.around(lines)
    latitudes = np.concatenate([line.latitudes for line in lines])
    longitudes = np.concatenate([line.longitudes for line in lines])
    south, north = latitudes.min() - _AROUND, latitudes.max() + _AROUND
    west, east = longitudes.min() - _AROUND, longitudes.max() + _AROUND
    found = []
    for row in _rows():
        kinds, latitude, longitude, height, local, *own = row.split("\t")
        if not (south <= float(latitude) <= north and west <= float(longitude) <= east):
            continue
        fields = dict(each.split("=", 1) for each in own)
        links = int(fields.pop("links", "0"))
        metres = int(fields.pop("metres", "0"))
        name = _name_in(locale, local, fields)
        x, y = plane.metres(np.asarray(float(latitude)), np.asarray(float(longitude)))
        away = np.hypot(course.x - float(x), course.y - float(y))
        reach = _WIDE.get(kinds, _NEAR_THE_TOP if height and kinds != "cobbles" else ON_IT)
        # The height says which place on the way it is.
        rough = (
            bool(height)
            and kinds != "circuit"
            and _to_the_minute(latitude)
            and _to_the_minute(longitude)
        )
        if not name:
            continue
        high = float(height) if height else None
        for along, near in _visits(course, away, reach, rough):
            found.append(
                Passed(frozenset(kinds.split(",")), name, along, high, near, rough, links, metres)
            )
    return sorted(found, key=lambda each: each.along)


def _visits(
    course: Course, away: np.ndarray, reach: float, rough: bool
) -> Iterator[tuple[float, float]]:
    """One position and distance for each visit. For a rounded location use the highest
    point of the road nearby. Otherwise use the nearest point."""
    within = np.flatnonzero(away <= reach + rough * _A_MINUTE)
    heights = course.altitudes if rough else None
    breaks = np.flatnonzero(np.diff(course.along[within]) > _AGAIN) + 1
    for once in np.split(within, breaks):
        if len(once):
            best = np.argmin(away[once]) if heights is None else np.argmax(heights[once])
            yield float(course.along[once[best]]), float(away[once[best]])


def hardest_of(passed: Sequence[Passed], course: Course, many: int) -> list[Passed]:
    """The best known sectors, then the longest. Effort breaks ties. Show them in ride order."""
    sensor = next(iter(course.sensed), None)

    def effort(each: Passed) -> float:
        since, until = max(each.along - _ABOUT, 0.0), min(each.along + _ABOUT, course.length)
        if sensor is None:
            return course.speed(since, until)
        return float(np.nan_to_num(course.mean(sensor, since, until)))

    def rank(each: Passed) -> tuple[int, int, float]:
        return each.links, each.metres, effort(each)

    # Ridden more than once, it is told of once.
    best = list({each.name: each for each in sorted(passed, key=rank)}.values())
    best = sorted(best, key=rank, reverse=True)[: max(many, 0)]
    return sorted(best, key=lambda each: each.along)


def sectors_on(passed: Sequence[Passed]) -> list[Passed]:
    """The cobbled ones. Two names for one spot are none: nobody knows which was ridden."""
    cobbled = [each for each in passed if "cobbles" in each.kinds]
    return [
        each
        for each in cobbled
        if not any(
            other.name != each.name and abs(other.along - each.along) <= _ONE_SPOT
            for other in cobbled
        )
    ]


def _to_the_minute(degrees: str) -> bool:
    minutes = float(degrees) * 60
    return abs(minutes - round(minutes)) < 0.0061


def _rows() -> list[str]:
    packed = _FILE.read_bytes()
    return lzma.decompress(packed).decode().splitlines()


def _name_in(locale: str, local: str, names: dict[str, str]) -> str:
    """What it is called in the language of the film, or there."""
    wanted = locale.lower()
    name = names.get(wanted) or names.get(wanted.split("-")[0]) or local
    # "col de Vence" stands by itself on a map.
    return name[:1].upper() + name[1:]
