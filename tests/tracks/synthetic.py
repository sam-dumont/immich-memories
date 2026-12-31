"""Invented recordings, written as GPX, TCX and FIT files.

Every route is arithmetic in the middle of the South Atlantic, where nobody lives.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

LAT, LON = -30.0, -20.0
START = datetime(2024, 6, 1, 8, 0, tzinfo=UTC)
METRES_PER_DEGREE = 111_194.9
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)


@dataclass(frozen=True)
class Fix:
    """One recorded point."""

    time: datetime
    lat: float
    lon: float
    alt: float = 120.0
    watts: int | None = None
    bpm: int = 151


def north(metres: float, lat: float = LAT) -> float:
    """The latitude `metres` north of `lat`."""
    return lat + metres / METRES_PER_DEGREE


def ride(
    *,
    start: datetime = START,
    hours: float = 4.0,
    kmh: float = 20.0,
    lat: float = LAT,
    lon: float = LON,
    every: int = 30,
) -> list[Fix]:
    """A steady line due north, one point every `every` seconds."""
    count = int(hours * 3600 / every) + 1
    return [
        Fix(
            start + timedelta(seconds=i * every),
            north(kmh / 3.6 * i * every, lat),
            lon,
            100 + 20 * math.sin(i / 50),
        )
        for i in range(count)
    ]


def _z(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def gpx(
    fixes: list[Fix],
    *,
    sport: str = "cycling",
    head: str = "",
    maker: str = "synthetic",
    climb: int | None = None,
    metres: float | None = None,
    seconds: float | None = None,
) -> bytes:
    """`climb`, `metres` and `seconds` are the totals a device writes beside the track."""
    said = {"Distance": metres, "TimerTime": seconds, "Ascent": climb}
    stats = "".join(
        f"<gpxtrkx:{name}>{value}</gpxtrkx:{name}>"
        for name, value in said.items()
        if value is not None
    )
    total = (
        "<extensions><gpxtrkx:TrackStatsExtension><gpxtrkx:MovingTime>60</gpxtrkx:MovingTime>"
        f"{stats}</gpxtrkx:TrackStatsExtension></extensions>"
        if stats
        else ""
    )
    points = "".join(
        f'<trkpt lat="{f.lat:.7f}" lon="{f.lon:.7f}"><ele>{f.alt:.1f}</ele><time>{_z(f.time)}</time>'
        f"<extensions>{_said('pwr:PowerInWatts', f.watts)}<gpxtpx:TrackPointExtension><gpxtpx:hr>{f.bpm}</gpxtpx:hr>"
        "</gpxtpx:TrackPointExtension></extensions></trkpt>\n"
        for f in fixes
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n{head}'
        f'<gpx version="1.1" creator="{maker}" xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" '
        'xmlns:pwr="http://www.garmin.com/xmlschemas/PowerExtension/v1" '
        'xmlns:gpxtrkx="http://www.garmin.com/xmlschemas/TrackStatsExtension/v1">'
        "<metadata><name>Secret loop</name></metadata>"
        f"<trk><name>Secret loop</name><type>{sport}</type>{total}<trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


def tcx(
    fixes: list[Fix],
    *,
    sport: str = "Biking",
    maker: str = "synthetic",
    metres: float | None = None,
    seconds: float | None = None,
) -> bytes:
    said = {"TotalTimeSeconds": seconds, "DistanceMeters": metres}
    lap = "".join(f"<{name}>{value}</{name}>" for name, value in said.items() if value is not None)
    points = "".join(
        f"<Trackpoint><Time>{_z(f.time)}</Time><Position><LatitudeDegrees>{f.lat:.7f}"
        f"</LatitudeDegrees><LongitudeDegrees>{f.lon:.7f}</LongitudeDegrees></Position>"
        f"<AltitudeMeters>{f.alt:.1f}</AltitudeMeters>"
        f"<HeartRateBpm><Value>{f.bpm}</Value></HeartRateBpm>"
        '<Extensions><x:TPX xmlns:x="http://www.garmin.com/xmlschemas/ActivityExtension/v2">'
        f"<x:Speed>5.5</x:Speed>{_said('x:Watts', f.watts)}</x:TPX></Extensions></Trackpoint>\n"
        for f in fixes
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<TrainingCenterDatabase '
        'xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities>'
        f'<Activity Sport="{sport}"><Id>{_z(fixes[0].time)}</Id><Lap>{lap}<Calories/>'
        f"<Track>{points}</Track></Lap><Notes>Secret loop</Notes>"
        f"<Creator><Name>{maker}</Name></Creator></Activity></Activities>"
        "</TrainingCenterDatabase>"
    ).encode()


def _said(name: str, value: int | None) -> str:
    return "" if value is None else f"<{name}>{value}</{name}>"


def _crc(data: bytes) -> int:
    table = (
        *(0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401),
        *(0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400),
    )
    crc = 0
    for byte in data:
        for nibble in (byte & 0xF, byte >> 4):
            crc = (crc >> 4) ^ table[crc & 0xF] ^ table[nibble]
    return crc


def _definition(local: int, message: int, fields: list[tuple[int, int, int]]) -> bytes:
    body = struct.pack("<BBBHB", 0x40 | local, 0, 0, message, len(fields))
    return body + b"".join(struct.pack("<BBB", *field) for field in fields)


def fit(
    fixes: list[Fix],
    *,
    sport: int = 2,
    detail: int = 0,
    maker: int = 255,
    climb: int | None = None,
    metres: float | None = None,
    seconds: float | None = None,
    watts: int | None = None,
) -> bytes:
    """A FIT activity: `record` messages with a heart rate, then a `session`.

    `climb`, `metres`, `seconds` and `watts` are the session's totals; None writes the format's "unknown".

    Sport 2 is cycling; detail 58 is a virtual activity; maker 260 is a virtual-riding service.
    """

    def since(moment: datetime) -> int:
        return int((moment - FIT_EPOCH).total_seconds())

    def semicircles(degrees: float) -> int:
        return round(degrees * 2**31 / 180)

    # (field, size, base type): timestamp, latitude, longitude, altitude, heart rate, power.
    record = [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84), (3, 1, 0x02)]
    record.append((7, 2, 0x84))
    body = _definition(2, 0, [(0, 1, 0x00), (1, 2, 0x84)]) + struct.pack("<BBH", 2, 4, maker)
    body += _definition(0, 20, record)
    for f in fixes:
        body += struct.pack(
            "<BIiiHBH",
            0,
            since(f.time),
            semicircles(f.lat),
            semicircles(f.lon),
            round((f.alt + 500) * 5),
            f.bpm,
            0xFFFF if f.watts is None else f.watts,
        )
    body += _definition(
        1,
        18,
        [(253, 4, 0x86), (5, 1, 0x00), (6, 1, 0x00), (22, 2, 0x84)]
        + [(9, 4, 0x86), (8, 4, 0x86), (20, 2, 0x84)],
    )
    body += struct.pack(
        "<BIBBHIIH",
        1,
        since(fixes[-1].time),
        sport,
        detail,
        0xFFFF if climb is None else climb,
        0xFFFFFFFF if metres is None else round(metres * 100),
        0xFFFFFFFF if seconds is None else round(seconds * 1000),
        0xFFFF if watts is None else watts,
    )
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    return header + body + struct.pack("<H", _crc(header + body))
