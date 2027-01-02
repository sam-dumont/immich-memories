"""The words for track files: a file, the recordings in it, and what the folders hold."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from immich_memories.tracks.activity import kind_of_travel, stated_kind
from immich_memories.tracks.measuring import Source, way_of
from immich_memories.tracks.moving import device_timer, top_speed
from immich_memories.tracks.reading import Recording, TrackKind, TrackProblem
from immich_memories.tracks.rules import TOP_KMH, SportFamily

Place = tuple[float, float]
# About a hundred metres: enough to tell places apart, too coarse for a front door.
_PLACE_DECIMALS = 3
_TRACK_NAME = re.compile(rf"\.({'|'.join(TrackKind)})(\.gz)?$", re.IGNORECASE)
# Two files hold the same activity when they start, end and measure the same, in the same place:
# a device's FIT file and a site's GPX export of it round their times and positions differently.
SAME_MOMENT_S = 30.0
_SAME_LENGTH = 0.02
_SAME_PLACE_DEGREES = 0.01


def is_track_name(name: str) -> bool:
    """Whether a file in a folder or a zip is taken for a track: by its suffix, never hidden."""
    return not name.startswith(".") and _TRACK_NAME.search(name) is not None


def without_suffix(name: str) -> str:
    """A track file's name before its suffix, whichever of the formats and packed or not."""
    return _TRACK_NAME.sub("", name) if is_track_name(name) else name.rpartition(".")[0] or name


@dataclass(frozen=True)
class Span:
    """What is known about one recording of a file without opening it."""

    start: float
    end: float
    metres: float
    sport: str = ""
    detail: str = ""
    # Unknown when neither the device nor its altitudes can say.
    climb: float | None = None
    # Who says how long it is, and the seconds the device's timer ran.
    length_by: Source = Source.LINE
    timer: float | None = None
    # Where it began, where it ended, its point furthest from where it began, and the south-west
    # and north-east corners of the box around it.
    # WHY no repr: reprs reach logs and tracebacks.
    origin: Place = field(default=(0.0, 0.0), repr=False)
    finish: Place = field(default=(0.0, 0.0), repr=False)
    farthest: Place = field(default=(0.0, 0.0), repr=False)
    box: tuple[Place, Place] = field(default=((0.0, 0.0), (0.0, 0.0)), repr=False)

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class TrackFile:
    """One file of a folder. `id` is the digest of its content, "" when it can't be opened."""

    # WHY: a file name says where somebody went; reprs reach logs and tracebacks.
    name: str = field(repr=False)
    size: int
    modified_ns: int
    id: str
    kind: TrackKind | None = None
    spans: tuple[Span, ...] = ()
    problem: TrackProblem | None = None
    folder: str = field(default="", repr=False)


class FolderState(StrEnum):
    """What the last look at a folder found. Only the files of an open folder are used."""

    OPEN = "open"
    # Open, but a folder inside it is not.
    PARTLY = "partly"
    MISSING = "missing"
    CLOSED = "closed"
    # Nothing is left where files were: what an unmounted share looks like.
    EMPTY = "empty"
    # A share that stopped answering.
    SILENT = "silent"


@dataclass(frozen=True)
class TrackFolder:
    """One folder the app reads, as it was at the last look."""

    path: str = field(repr=False)
    own: bool
    # None before the first look.
    state: FolderState | None = None
    looked_at: float | None = None
    # Files that are there, and remembered ones that are not and so are not used.
    files: int = 0
    away: int = 0


@dataclass(frozen=True)
class Listing:
    """What the folders held at the last look."""

    # Usable files, oldest activity first, each activity once.
    tracks: tuple[TrackFile, ...] = ()
    unreadable: tuple[TrackFile, ...] = ()
    duplicates: tuple[TrackFile, ...] = ()
    # Files not read yet, and files past the limit.
    waiting: int = 0
    ignored: int = 0
    # Files of a folder that is not there now.
    away: int = 0

    @property
    def files(self) -> int:
        return (
            len(self.tracks)
            + len(self.unreadable)
            + len(self.duplicates)
            + self.waiting
            + self.ignored
        )


def spans_of(recordings: Iterable[Recording]) -> tuple[Span, ...]:
    """What to remember of the recordings of a file."""
    return tuple(_span(recording) for recording in recordings)


def _span(recording: Recording) -> Span:
    line = recording.line
    kmh = line.metres / max(line.seconds, 1.0) * 3.6
    kind = kind_of_travel((recording.sport, recording.detail), kmh)
    way = way_of(line, walked=kind is SportFamily.FOOT, total=recording.totals.metres)
    # A drive home can raise the average enough to hide the original sport on the map.
    sport = stated_kind(recording.sport) or stated_kind(recording.detail) or kind
    limit = TOP_KMH.get(sport)
    too_fast = limit is not None and (top_speed(line) or 0.0) * 3.6 > limit
    timer = recording.totals.seconds if recording.chronological else None
    farthest = int(line.metres_from(line.latitudes[0], line.longitudes[0]).argmax())

    def rounded(latitude: float, longitude: float) -> Place:
        return float(round(latitude, _PLACE_DECIMALS)), float(round(longitude, _PLACE_DECIMALS))

    def place(at: int) -> Place:
        return rounded(line.latitudes[at], line.longitudes[at])

    return Span(
        start=line.start,
        end=line.end,
        metres=round(way.metres, 1),
        sport=recording.sport,
        detail=recording.detail,
        climb=None if recording.climb is None else round(recording.climb),
        length_by=way.source if recording.chronological and not too_fast else Source.DOUBTFUL,
        timer=device_timer(line, kind, timer),
        origin=place(0),
        finish=place(-1),
        farthest=place(farthest),
        box=(
            rounded(line.latitudes.min(), line.longitudes.min()),
            rounded(line.latitudes.max(), line.longitudes.max()),
        ),
    )


def same_activity(one: tuple[Span, ...], other: tuple[Span, ...]) -> bool:
    """Whether two files hold the same activity, whatever their formats."""
    return len(one) == len(other) and all(
        abs(a.start - b.start) <= SAME_MOMENT_S
        and abs(a.end - b.end) <= SAME_MOMENT_S
        and abs(a.metres - b.metres) <= _SAME_LENGTH * max(a.metres, b.metres)
        and all(abs(x - y) <= _SAME_PLACE_DEGREES for x, y in zip(a.origin, b.origin, strict=True))
        for a, b in zip(one, other, strict=True)
    )


def each_once(entries: Iterable[TrackFile]) -> Listing:
    """Each activity once. Of two files that hold it, the device's own format is kept."""
    order = list(TrackKind)
    usable: list[TrackFile] = []
    unreadable: list[TrackFile] = []
    for entry in entries:
        (usable if entry.kind is not None else unreadable).append(entry)
    usable.sort(key=lambda e: (order.index(e.kind or TrackKind.GPX), e.name, e.folder))
    kept: list[TrackFile] = []
    by_minute: dict[int, list[TrackFile]] = {}
    duplicates: list[TrackFile] = []
    for entry in usable:
        minute = int(entry.spans[0].start // 60)
        nearby = [e for m in (minute - 1, minute, minute + 1) for e in by_minute.get(m, ())]
        if any(e.id == entry.id or same_activity(e.spans, entry.spans) for e in nearby):
            duplicates.append(entry)
            continue
        kept.append(entry)
        by_minute.setdefault(minute, []).append(entry)
    kept.sort(key=lambda e: (e.spans[0].start, e.name))
    return Listing(tuple(kept), tuple(unreadable), tuple(duplicates))
