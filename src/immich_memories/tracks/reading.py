"""Read a GPX, TCX or FIT file: positions, times, altitudes, the sport and the device's totals.

The three formats are read by libraries (gpxpy, tcxreader, fitdecode). What this module adds is
what a file from a stranger needs. An XML file is parsed by defusedxml with DTDs refused, which
rules out entity expansion and external entities, and is cut down to the few elements a route
needs before gpxpy or tcxreader sees it (`sieve.py`): names, notes and every sensor value but the
power and the heart rate are gone by then. In a FIT file we read positions, power and heart
rate, the fields that identify a foot pod, the sport, the maker, the totals and the zones.
Files are read one at a time, however many come in at once.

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
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from io import BytesIO
from itertools import islice, pairwise
from typing import TYPE_CHECKING, Any

import numpy as np

from immich_memories.tracks.climbing import climb_of, device_climb
from immich_memories.tracks.heart import told_heart
from immich_memories.tracks.line import Line, Point, Zones, epoch
from immich_memories.tracks.power import mean_power, told_power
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
    """What a device says of a whole recording: metres on the way, metres climbed, the seconds
    its timer ran, and the average power. None where the file doesn't say."""

    metres: float | None = None
    climb: float | None = None
    seconds: float | None = None
    watts: float | None = None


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
    chronological: bool = True


# (sport, detail), what the device says of all of it, the points, and FIT sensor data.
_Read = tuple[tuple[str, str], Totals, list[Point], "_Told | None"]
# Garmin's published word for the power, and the plain one most others write.
_GPX_POWER = ("PowerInWatts", "power")
# What a field that somebody added to a FIT file is called and measured in when it is the power.
_ADDED_POWER, _WATTS = {"power", "running power", "run power"}, {"w", "watt", "watts"}
_POD_POWER = _ADDED_POWER | {"stryd power"}
# Older Stryd apps declare these together without naming the pod.
_POD_FIELDS = {"form power", "leg spring stiffness"}
# Parent to the children worth reading. Anything else in the file is
# dropped before a reader sees it.
_GPX = Schema(
    root="gpx",
    children={
        "gpx": ("trk",),
        "trk": ("type", "extensions", "trkseg"),
        "extensions": ("TrackStatsExtension", "TrackPointExtension", *_GPX_POWER),
        "TrackStatsExtension": ("Distance", "Ascent", "TimerTime"),
        "trkseg": ("trkpt",),
        "trkpt": ("ele", "time", "extensions"),
        "TrackPointExtension": ("hr",),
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
        "Trackpoint": ("Time", "Position", "AltitudeMeters", "HeartRateBpm", "Extensions"),
        "HeartRateBpm": ("Value",),
        "Extensions": ("TPX",),
        "TPX": ("Watts",),
        "Position": ("LatitudeDegrees", "LongitudeDegrees"),
    },
    attributes={"Activity": ("Sport",)},
    point="Trackpoint",
    needs="Time",
    namespaces={
        "TrainingCenterDatabase": "http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2",
        "TPX": "http://www.garmin.com/xmlschemas/ActivityExtension/v2",
    },
    whole="Lap",
    totals=("TotalTimeSeconds", "DistanceMeters"),
)
_FIT_TOTALS = {
    "metres": "total_distance",
    "climb": "total_ascent",
    "seconds": "total_timer_time",
}
_FIT_AVERAGE_POWER = "avg_power"
_FIT_ZONES = {"powers": "time_in_power_zone", "hearts": "time_in_hr_zone"}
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
        (sport, detail), totals, points, told = _READERS[kind](payload)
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
    points = [point for point in points if _on_earth(point)]
    conflicts = _clock_conflicts(points)
    line = Line.of(points).on_land()
    if len(line) < 2:
        raise TrackUnreadable(TrackProblem.NO_ROUTE)
    if told is not None:
        line, totals = told.measured(line, sport, totals)
    else:
        line = told_power(line, totals.watts)
    line = told_heart(line)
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
            climb_of(day) if totals.climb is None else device_climb(day, totals.climb),
            totals,
            chronological=bisect_left(conflicts, day.start) == bisect_right(conflicts, day.end),
        )
        for day in outings
    )
    if not recordings:
        raise TrackUnreadable(TrackProblem.NO_ROUTE)
    return kind, recordings


def _clock_conflicts(points: Sequence[Point]) -> list[float]:
    # Line.of sorts and drops duplicate times. Remember where that changed the route.
    return sorted(b[0] for a, b in pairwise(points) if a[0] >= b[0] and a[:3] != b[:3])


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


def _on_earth(point: Point) -> bool:
    _, latitude, longitude, *_ = point
    # (0, 0) is what a device writes before it knows where it is.
    return abs(latitude) <= 90 and abs(longitude) <= 180 and (latitude, longitude) != (0.0, 0.0)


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
            _point(
                point.time,
                point.latitude,
                point.longitude,
                point.elevation,
                *_sensors_of(point),
            )
            for track in gpx.tracks
            for segment in track.segments
            for point in segment.points
            if point.time is not None
        ]
    totals = _totals(sieve.totals, metres="Distance", climb="Ascent", seconds="TimerTime")
    return (_outdoors(sport), ""), totals, found, None


def _read_tcx(payload: bytes) -> _Read:
    from tcxreader.tcxreader import TCXReader

    sport, found = "", []
    sieve = Sieve(_TCX)
    for document in _route_only(payload, sieve):
        # It hands its argument to ElementTree.parse, which reads an open file as well as a path.
        exercise = TCXReader().read(BytesIO(document))
        sport = sport or exercise.activity_type or ""
        found += [
            _point(
                point.time,
                point.latitude,
                point.longitude,
                point.elevation,
                point.tpx_ext.get("Watts"),
                point.hr_value,
            )
            for point in exercise.trackpoints
            if point.time is not None and point.latitude is not None and point.longitude is not None
        ]
    totals = _totals(sieve.totals, metres="DistanceMeters", seconds="TotalTimeSeconds")
    return (_outdoors(sport), ""), totals, found, None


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


class _Told:
    """What a FIT file says beside its positions."""

    def __init__(self) -> None:
        self.sports: list[str] = []
        self.details: list[str] = []
        self.sessions: list[dict[str, Any]] = []
        self.zones: list[Zones] = []
        self.pod = _FootPod()

    def note(self, frame: Any) -> None:
        if frame.name == "field_description":
            self.pod.describe(frame)
        if frame.name == "file_id":
            _refuse_virtual([str(frame.get_value("manufacturer", fallback="") or "")])
        if frame.name in {"session", "time_in_zone"}:
            self.zones.extend(_zones(frame))
        if frame.name in {"session", "sport"}:
            self.sports.append(_word(str(frame.get_value("sport", fallback="") or "")))
            self.details.append(_word(str(frame.get_value("sub_sport", fallback="") or "")))
            self.sessions.extend(_session(frame))

    def measured(self, line: Line, sport: str, totals: Totals) -> tuple[Line, Totals]:
        """A watch's average and power zones say nothing about a foot pod's readings."""
        zones = self.zones if len(self.sessions) == 1 else []
        if sport == "running" and self.pod.samples:
            readings = told_power(self.pod.readings(line), None)
            if mean_power(readings) is not None:
                hearts = next((z for z in zones if z.of == "hearts"), None)
                return replace(readings, zones=hearts), replace(totals, watts=None)
            line = self.pod.watch(line)
        own = max(zones, key=lambda each: each.of, default=None)
        return replace(told_power(line, totals.watts), zones=own), totals


class _FootPod:
    """Identify a Stryd field by the other fields declared by the same FIT app."""

    def __init__(self) -> None:
        self._names: dict[int, set[str]] = {}
        self._index: int | None = None
        self.samples: dict[float, float | None] = {}
        self._silent: set[float] = set()

    def describe(self, frame: Any) -> None:
        index = frame.get_value("developer_data_index", fallback=None)
        if self._index is not None or not isinstance(index, int):
            return
        name = str(frame.get_value("field_name", fallback="")).replace("_", " ").lower()
        names = self._names.setdefault(index, set())
        if name in _POD_FIELDS:
            names.add(name)
        if name.startswith("stryd ") or names >= _POD_FIELDS:
            self._index = index

    def record(self, frame: Any, point: Point) -> None:
        # As in Line.of, the first position at a time keeps its own readings.
        time = point[0]
        if self._index is None or time in self.samples or not _on_earth(point):
            return
        watch = None
        for field in frame.fields:
            index = getattr(field.field_def, "dev_data_index", None)
            if index is None and field.name == "power":
                watch = field.value
            if (
                index == self._index
                and str(field.name).replace("_", " ").lower() in _POD_POWER
                and str(field.units).lower() in _WATTS
            ):
                self.samples[time] = _amount(field.value)
                # FIT stores native fields before the developer fields.
                if watch is None:
                    self._silent.add(time)
                return

    def readings(self, line: Line) -> Line:
        powers = np.array([self.samples.get(t) for t in line.times], dtype=float)
        return replace(line, powers=powers)

    def watch(self, line: Line) -> Line:
        # The usual reader fills a missing native field from a developer field.
        # When the pod drops out, keep the watch's own gaps too.
        silent = np.isin(line.times, list(self._silent))
        return replace(line, powers=np.where(silent, np.nan, line.powers))


def _read_fit(payload: bytes) -> _Read:
    import fitdecode

    told = _Told()

    def positions() -> Iterator[Point]:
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
                if frame.name != "record":
                    told.note(frame)
                elif (point := _fit_point(frame)) is not None:
                    told.pod.record(frame, point)
                    yield point

    points = list(islice(positions(), MAX_TRACK_POINTS + 1))
    if len(points) > MAX_TRACK_POINTS:
        raise TooMuch
    # The session is where the sport stands, and it comes after the points.
    _refuse_virtual(told.details)
    names = next(filter(None, told.sports), ""), next(filter(None, told.details), "")
    return names, _fit_totals(told.sessions), points, told


def _fit_totals(sessions: Sequence[Mapping[str, Any]]) -> Totals:
    # One average of several sessions would have to be weighed: only the one of a single is read.
    watts = _amount(sessions[0].get(_FIT_AVERAGE_POWER)) if len(sessions) == 1 else None
    return replace(_totals(sessions, **_FIT_TOTALS), watts=watts)


def _zones(frame: Any) -> Iterator[Zones]:
    """The seconds in each zone as the device counted them over all of an outing. It knows
    somebody's own zones; nobody else can say what they are."""
    if frame.name != "session" and frame.get_value("reference_mesg", fallback=None) != "session":
        return
    for column, name in _FIT_ZONES.items():
        said = frame.get_value(name, fallback=None)
        seconds = [_amount(each) or 0.0 for each in said] if isinstance(said, (list, tuple)) else []
        if sum(each > 0 for each in seconds) > 1:
            yield Zones(column, tuple(seconds))


def _session(frame: Any) -> Iterator[dict[str, Any]]:
    if frame.name == "session":
        said = (*_FIT_TOTALS.values(), _FIT_AVERAGE_POWER)
        yield {name: frame.get_value(name, fallback=None) for name in said}


def _fit_point(frame: Any) -> Point | None:
    latitude = frame.get_value("position_lat", fallback=None)
    longitude = frame.get_value("position_long", fallback=None)
    moment = frame.get_value("timestamp", fallback=None)
    if latitude is None or longitude is None or not hasattr(moment, "timestamp"):
        return None
    altitude = frame.get_value("enhanced_altitude", fallback=None)
    if altitude is None:
        altitude = frame.get_value("altitude", fallback=None)
    return _point(
        moment,
        latitude * _DEGREES_PER_SEMICIRCLE,
        longitude * _DEGREES_PER_SEMICIRCLE,
        altitude,
        _fit_power(frame),
        frame.get_value("heart_rate", fallback=None),
    )


def _fit_power(frame: Any) -> Any:
    """The power, or what a sensor added under a name of its own: a foot pod writes several values
    in watts, and only one of them is the power."""
    if (known := frame.get_value("power", fallback=None)) is not None:
        return known
    added = {
        str(field.name).replace("_", " ").lower(): field.value
        for field in frame.fields
        if str(field.units).lower() in _WATTS
    }
    return next((value for name, value in added.items() if name in _ADDED_POWER), None)


_READERS = {TrackKind.GPX: _read_gpx, TrackKind.TCX: _read_tcx, TrackKind.FIT: _read_fit}


def _point(
    moment: datetime,
    latitude: float,
    longitude: float,
    altitude: float | None,
    watts: Any,
    beats: Any,
) -> Point:
    return epoch(moment), latitude, longitude, altitude, _amount(watts), _amount(beats)


def _sensors_of(point: Any) -> tuple[str | None, str | None]:
    """What a GPX point says of the power and of the heart."""
    found = {said.tag: said.text for each in point.extensions for said in each.iter()}
    watts = next((found[name] for name in _GPX_POWER if name in found), None)
    return watts, found.get("hr")


def _word(raw: str) -> str:
    """A short plain word, whatever the file wrote there."""
    word = _NEW_WORD.sub("_", raw.strip()).lower()
    return word if word.isascii() and word.replace("_", "").isalnum() and len(word) <= 32 else ""
