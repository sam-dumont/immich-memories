"""Read a GPX, TCX or FIT file: positions, times, altitudes, the sport and the device's totals.

The three formats are read by libraries (gpxpy, tcxreader, fitdecode). What this module adds is
what a file from a stranger needs. An XML file is parsed by defusedxml with DTDs refused, which
rules out entity expansion and external entities, and is cut down to the few elements a route
needs before gpxpy or tcxreader sees it (`sieve.py`): names, notes, heart rate and every other
sensor value are gone by then. In a FIT file only `record` positions, the sport, the maker and
three totals (the way, the climbing, the time on the way) are looked at. Files are read one at a
time, however many come in at once.

An indoor or virtual ride is refused: some of them come with positions, in places nobody went to.

Every failure is a `TrackUnreadable` with a reason code. The library's own message is dropped,
because it quotes the file.
"""

from __future__ import annotations

import gzip
import math
import re
import threading
import zlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from itertools import islice
from typing import TYPE_CHECKING, Any

from immich_memories.tracks.climbing import climb_of
from immich_memories.tracks.line import Line, epoch
from immich_memories.tracks.sieve import (
    MAX_TRACK_POINTS,
    OtherRoot,
    Schema,
    Sieve,
    TooMuch,
    documents,
)

if TYPE_CHECKING:
    from datetime import datetime

MAX_TRACK_BYTES = 25 * 1024 * 1024
# Every message of a FIT file, those without a position included: they take as long to read.
MAX_FIT_MESSAGES = 500_000
# One file can hold a whole trip; a silence this long starts another recording.
RECORDING_SILENCE_S = 4 * 3600
# Longer than this without a silence is a journey on which nobody stopped the watch.
_WHOLE_OUTING_S = 24 * 3600
# It is cut into days at three at night by the sun: people sleep, and clocks are past midnight.
_NIGHT_S = 3 * 3600
_SHORTEST_DAY_S = 3600
# Held while a file is read, and around loading it too where many can come in together.
ONE_AT_A_TIME = threading.RLock()
_DEGREES_PER_SEMICIRCLE = 180.0 / 2**31
# Between the words of "Trail run", "trail-run" and "TrailRun".
_NEW_WORD = re.compile(r"[\s-]+|(?<=[a-z])(?=[A-Z])")


class TrackKind(StrEnum):
    """The three formats, each value also the file's suffix."""

    FIT = "fit"
    TCX = "tcx"
    GPX = "gpx"


class TrackProblem(StrEnum):
    """Why a file gives no route."""

    NOT_A_TRACK = "not_a_track"
    TOO_LARGE = "too_large"
    DAMAGED = "damaged"
    NO_ROUTE = "no_route"
    NO_ACCESS = "no_access"
    NOT_OUTDOORS = "not_outdoors"


class TrackUnreadable(Exception):
    """A file that gives no route, with the reason and nothing of its content."""

    def __init__(self, problem: TrackProblem) -> None:
        super().__init__(str(problem))
        self.problem = problem


@dataclass(frozen=True)
class Totals:
    """What a device says of a whole recording: metres on the way, metres climbed, and the seconds
    its timer ran. None where the file doesn't say."""

    metres: float | None = None
    climb: float | None = None
    seconds: float | None = None


@dataclass(frozen=True)
class Recording:
    """One outing of a file: its line and what the device called it ("" when it didn't say).

    `climb` is the device's own total, else one counted from the altitudes; None when neither
    can be told.
    """

    line: Line
    sport: str
    # FIT's second word for it, such as "gravel_cycling" or "commuting".
    detail: str = ""
    climb: float | None = None
    totals: Totals = Totals()


_Point = tuple[float, float, float, float | None]
# (sport, detail), what the device says of all of it, and the points.
_Read = tuple[tuple[str, str], Totals, list[_Point]]
# Parent to the children worth reading. Anything else in the file, health data included, is
# dropped before a reader sees it.
_GPX = Schema(
    root="gpx",
    children={
        "gpx": ("trk",),
        "trk": ("type", "extensions", "trkseg"),
        "extensions": ("TrackStatsExtension",),
        "TrackStatsExtension": ("Distance", "Ascent", "TimerTime"),
        "trkseg": ("trkpt",),
        "trkpt": ("ele", "time"),
    },
    attributes={"trkpt": ("lat", "lon")},
    point="trkpt",
    needs="time",
    whole="trk",
    totals=("Distance", "Ascent", "TimerTime"),
)
_TCX = Schema(
    root="TrainingCenterDatabase",
    children={
        "TrainingCenterDatabase": ("Activities",),
        "Activities": ("Activity",),
        "Activity": ("Lap",),
        "Lap": ("TotalTimeSeconds", "DistanceMeters", "Track"),
        "Track": ("Trackpoint",),
        "Trackpoint": ("Time", "Position", "AltitudeMeters"),
        "Position": ("LatitudeDegrees", "LongitudeDegrees"),
    },
    attributes={"Activity": ("Sport",)},
    point="Trackpoint",
    needs="Time",
    namespace="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2",
    whole="Lap",
    totals=("TotalTimeSeconds", "DistanceMeters"),
)
_FIT_TOTALS = {
    "metres": "total_distance",
    "climb": "total_ascent",
    "seconds": "total_timer_time",
}
# Devices and services that write positions for a ride on the spot.
_VIRTUAL_MAKERS = (
    *("zwift", "rouvy", "mywhoosh", "bkool", "virtugo", "onelap", "fulgaz", "virtualtraining"),
    *("trainer_road", "trainerroad", "the_sufferfest", "wahoo_systm", "ictrainer", "tacx"),
)


def kind_of(payload: bytes) -> TrackKind | None:
    """The format the content says it is; the file's name is never asked."""
    if payload[8:12] == b".FIT":
        return TrackKind.FIT
    head = payload[:4096]
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        head = head.replace(b"\x00", b"")
    if b"<gpx" in head or b":gpx" in head:
        return TrackKind.GPX
    return TrackKind.TCX if b"TrainingCenterDatabase" in head else None


def read_track(payload: bytes) -> tuple[TrackKind, tuple[Recording, ...]]:
    """The recordings of one file, oldest first; TrackUnreadable when it gives none."""
    with ONE_AT_A_TIME:
        return _read(payload)


def _read(payload: bytes) -> tuple[TrackKind, tuple[Recording, ...]]:
    if len(payload) > MAX_TRACK_BYTES:
        raise TrackUnreadable(TrackProblem.TOO_LARGE)
    payload = _unpacked(payload)
    kind = kind_of(payload)
    if kind is None:
        raise TrackUnreadable(TrackProblem.NOT_A_TRACK)
    try:
        (sport, detail), totals, points = _READERS[kind](payload)
    except TrackUnreadable:
        raise
    except TooMuch:
        raise TrackUnreadable(TrackProblem.TOO_LARGE) from None
    except OtherRoot:
        raise TrackUnreadable(TrackProblem.NOT_A_TRACK) from None
    # WHY: a damaged file can fail anywhere inside three parsers, and what they raise quotes
    # the file. A track never stops a film, so every one of them is the same answer.
    except Exception:  # noqa: BLE001
        raise TrackUnreadable(TrackProblem.DAMAGED) from None
    line = Line.of(point for point in points if _on_earth(point))
    if len(line) < 2:
        raise TrackUnreadable(TrackProblem.NO_ROUTE)
    parts = line.split(line.times[1:] - line.times[:-1] > RECORDING_SILENCE_S)
    outings = [day for part in parts if len(part) > 1 for day in _days_of(part) if len(day) > 1]
    # The file's totals are those of all of it: of several days they say nothing about any one.
    if len(outings) > 1:
        totals = Totals()
    recordings = tuple(
        Recording(
            day,
            sport,
            detail,
            climb_of(day) if totals.climb is None else totals.climb,
            totals,
        )
        for day in outings
    )
    if not recordings:
        raise TrackUnreadable(TrackProblem.NO_ROUTE)
    return kind, recordings


def _days_of(line: Line) -> list[Line]:
    """A recording that ran for days, one line a day; any other as it is."""
    if line.seconds <= _WHOLE_OUTING_S:
        return [line]
    # The sun is four minutes ahead for every degree east, so no time zone has to be known.
    solar = line.times + line.longitudes * 240 - _NIGHT_S
    nights = solar[1:] // 86_400 > solar[:-1] // 86_400
    inside = (line.times[1:] - line.start >= _SHORTEST_DAY_S) & (
        line.end - line.times[1:] >= _SHORTEST_DAY_S
    )
    return line.split(nights & inside)


def _unpacked(payload: bytes) -> bytes:
    """What a gzip file holds, as sites export their FIT files, and any other file as it is."""
    if not payload.startswith(b"\x1f\x8b"):
        return payload
    try:
        with gzip.open(BytesIO(payload)) as packed:
            unpacked = packed.read(MAX_TRACK_BYTES + 1)
    except (OSError, EOFError, zlib.error):
        raise TrackUnreadable(TrackProblem.DAMAGED) from None
    if len(unpacked) > MAX_TRACK_BYTES:
        raise TrackUnreadable(TrackProblem.TOO_LARGE)
    return unpacked


def _on_earth(point: _Point) -> bool:
    _, latitude, longitude, altitude = point
    # (0, 0) is what a device writes before it knows where it is.
    return (
        abs(latitude) <= 90
        and abs(longitude) <= 180
        and (latitude, longitude) != (0.0, 0.0)
        and (altitude is None or math.isfinite(altitude))
    )


def _bounded(frames: Iterable[Any]) -> Iterator[Any]:
    for number, frame in enumerate(frames):
        if number > MAX_FIT_MESSAGES:
            raise TooMuch
        yield frame


def _refuse_virtual(words: Iterable[str]) -> None:
    """TrackUnreadable when the sport or the maker says that nobody went anywhere."""
    for word in map(_word, words):
        if word.startswith(("virtual", "indoor")) or word == "treadmill":
            raise TrackUnreadable(TrackProblem.NOT_OUTDOORS)
        if word.startswith(_VIRTUAL_MAKERS):
            raise TrackUnreadable(TrackProblem.NOT_OUTDOORS)


def _read_gpx(payload: bytes) -> _Read:
    import gpxpy

    sport, found = "", []
    sieve = Sieve(_GPX)
    for document in _route_only(payload, sieve):
        gpx = gpxpy.parse(document, version="1.1")
        sport = sport or next((track.type for track in gpx.tracks if track.type), None) or ""
        found += [
            _point(point.time, point.latitude, point.longitude, point.elevation)
            for track in gpx.tracks
            for segment in track.segments
            for point in segment.points
            if point.time is not None
        ]
    totals = _totals(sieve.totals, metres="Distance", climb="Ascent", seconds="TimerTime")
    return (_outdoors(sport), ""), totals, found


def _read_tcx(payload: bytes) -> _Read:
    from tcxreader.tcxreader import TCXReader

    sport, found = "", []
    sieve = Sieve(_TCX)
    for document in _route_only(payload, sieve):
        # It hands its argument to ElementTree.parse, which reads an open file as well as a path.
        exercise = TCXReader().read(BytesIO(document))
        sport = sport or exercise.activity_type or ""
        found += [
            _point(point.time, point.latitude, point.longitude, point.elevation)
            for point in exercise.trackpoints
            if point.time is not None and point.latitude is not None and point.longitude is not None
        ]
    totals = _totals(sieve.totals, metres="DistanceMeters", seconds="TotalTimeSeconds")
    return (_outdoors(sport), ""), totals, found


def _totals(parts: Sequence[Mapping[str, Any]], **names: str) -> Totals:
    """What the parts of a file come to together, for each total that every one of them has."""
    found = {}
    for total, name in names.items():
        known = [_amount(part.get(name)) for part in parts]
        said = [amount for amount in known if amount is not None]
        found[total] = sum(said) if said and len(said) == len(known) else None
    return Totals(**found)


def _amount(raw: Any) -> float | None:
    try:
        amount = float(raw)
    except (TypeError, ValueError):
        return None
    return amount if math.isfinite(amount) and amount >= 0 else None


def _outdoors(sport: str) -> str:
    word = _word(sport)
    _refuse_virtual([word])
    return word


def _route_only(payload: bytes, sieve: Sieve) -> Iterator[bytes]:
    """The file as small documents that hold its route and nothing else."""
    # Some sites put blanks before the XML declaration, which the parser takes for damage.
    yield from documents(payload.lstrip(), sieve)
    _refuse_virtual(sieve.makers)


def _read_fit(payload: bytes) -> _Read:
    import fitdecode

    sports: list[str] = []
    details: list[str] = []
    sessions: list[dict[str, Any]] = []

    def positions() -> Iterator[_Point]:
        # IGNORE: real devices reference developer fields they never defined. A failed checksum
        # is damage, and a route from damaged bytes is worse than none.
        with fitdecode.FitReader(
            BytesIO(payload),
            check_crc=fitdecode.CrcCheck.RAISE,
            error_handling=fitdecode.ErrorHandling.IGNORE,
        ) as reader:
            for frame in _bounded(reader):
                if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                if frame.name == "file_id":
                    _refuse_virtual([str(frame.get_value("manufacturer", fallback="") or "")])
                elif frame.name in {"session", "sport"}:
                    sports.append(_word(str(frame.get_value("sport", fallback="") or "")))
                    details.append(_word(str(frame.get_value("sub_sport", fallback="") or "")))
                    sessions.extend(_session(frame))
                elif frame.name == "record" and (point := _fit_point(frame)) is not None:
                    yield point

    points = list(islice(positions(), MAX_TRACK_POINTS + 1))
    if len(points) > MAX_TRACK_POINTS:
        raise TooMuch
    # The session is where the sport stands, and it comes after the points.
    _refuse_virtual(details)
    names = next(filter(None, sports), ""), next(filter(None, details), "")
    return names, _totals(sessions, **_FIT_TOTALS), points


def _session(frame: Any) -> Iterator[dict[str, Any]]:
    if frame.name == "session":
        yield {name: frame.get_value(name, fallback=None) for name in _FIT_TOTALS.values()}


def _fit_point(frame: Any) -> _Point | None:
    latitude = frame.get_value("position_lat", fallback=None)
    longitude = frame.get_value("position_long", fallback=None)
    moment = frame.get_value("timestamp", fallback=None)
    if latitude is None or longitude is None or not hasattr(moment, "timestamp"):
        return None
    altitude = frame.get_value("enhanced_altitude", fallback=None)
    if altitude is None:
        altitude = frame.get_value("altitude", fallback=None)
    return _point(
        moment, latitude * _DEGREES_PER_SEMICIRCLE, longitude * _DEGREES_PER_SEMICIRCLE, altitude
    )


_READERS = {TrackKind.GPX: _read_gpx, TrackKind.TCX: _read_tcx, TrackKind.FIT: _read_fit}


def _point(moment: datetime, latitude: float, longitude: float, altitude: float | None) -> _Point:
    return epoch(moment), latitude, longitude, altitude


def _word(raw: str) -> str:
    """A short plain word, whatever the file wrote there."""
    word = _NEW_WORD.sub("_", raw.strip()).lower()
    return word if word.isascii() and word.replace("_", "").isalnum() and len(word) <= 32 else ""
