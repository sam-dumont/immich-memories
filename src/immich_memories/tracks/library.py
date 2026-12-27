"""The track files the app keeps, and what is known about each without reading it again.

They live in `tracks/` beside the store's default place, on the app's own data volume. An upload
and a file copied there by hand end up the same. The originals are the owner's: nothing here or
in any cache cleanup changes or removes one, except a deletion the owner asked for.

`.index.json` in the same folder remembers when each recording took place, so a film opens only
the files of its own period, and three rounded places a recording, so an outing can be compared
with the others without opening them all. It is as private as the originals beside it, belongs to
no store (so SQLite and PostgreSQL installs behave the same), and is rebuilt when it is missing.
`.lines/` keeps the lines themselves (`kept_lines.py`), so a film never parses a file again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from immich_memories.security import create_private_directory, write_secret_file
from immich_memories.tracks.kept_lines import KeptLines
from immich_memories.tracks.measuring import Source, on_foot, way_of
from immich_memories.tracks.reading import (
    MAX_TRACK_BYTES,
    Recording,
    TrackKind,
    TrackProblem,
    TrackUnreadable,
    read_track,
)

logger = logging.getLogger(__name__)

TRACKS_FOLDER = "tracks"
INDEX_FILE = ".index.json"
# Raise it when `read_track` starts to read a file differently: every entry is then read again.
INDEX_VERSION = 2
MAX_TRACK_FILES = 10_000
# An upload into a folder that was just filled by hand doesn't wait for all of it to be read; a
# copy it misses is still found, and used once, by the next refresh.
_ADD_BUDGET_S = 5.0
# During an upload the folder is looked through again this often.
_LOOK_AGAIN_S = 30.0
# A folder of years of files takes minutes to read once; stopping half-way loses this much.
_SAVE_EVERY_S = 15.0
# About a hundred metres: enough to tell places apart, too coarse for a front door.
_PLACE_DECIMALS = 3
Place = tuple[float, float]
# How many files were read, and how many there are to read.
OnRead = Callable[[int, int], None]
_TRACK_NAME = re.compile(rf"\.({'|'.join(TrackKind)})(\.gz)?$", re.IGNORECASE)
# Two files hold the same activity when they start, end and measure the same, in the same place:
# a device's FIT file and a site's GPX export of it round their times and positions differently.
_SAME_MOMENT_S = 30.0
_SAME_LENGTH = 0.02
_SAME_PLACE_DEGREES = 0.01
_TRACK_ID = re.compile(r"[0-9a-f]{64}")


def is_track_name(name: str) -> bool:
    """Whether a file in a folder or a zip is taken for a track: by its suffix, never hidden."""
    return not name.startswith(".") and _TRACK_NAME.search(name) is not None


class TrackLibraryFull(Exception):
    """The folder already holds as many files as the app reads."""


class TrackFolderClosed(Exception):
    """The app has no permission to write in the folder."""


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
    # Where it began, where it ended, and its point furthest from where it began.
    # WHY no repr: reprs reach logs and tracebacks.
    origin: Place = field(default=(0.0, 0.0), repr=False)
    finish: Place = field(default=(0.0, 0.0), repr=False)
    farthest: Place = field(default=(0.0, 0.0), repr=False)

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class TrackFile:
    """One file of the folder. `id` is the digest of its content, "" when it can't be opened."""

    # WHY: a file name says where somebody went; reprs reach logs and tracebacks.
    name: str = field(repr=False)
    size: int
    modified_ns: int
    id: str
    kind: TrackKind | None = None
    spans: tuple[Span, ...] = ()
    problem: TrackProblem | None = None


@dataclass(frozen=True)
class Listing:
    """What the folder holds now."""

    # Usable files, oldest activity first, each activity once.
    tracks: tuple[TrackFile, ...] = ()
    unreadable: tuple[TrackFile, ...] = ()
    duplicates: tuple[TrackFile, ...] = ()
    # New files a bounded refresh did not get to, and files past MAX_TRACK_FILES.
    waiting: int = 0
    ignored: int = 0
    # Whether the folder, or one inside it, can't be opened: its files are missing here.
    closed: bool = False

    @property
    def files(self) -> int:
        return (
            len(self.tracks)
            + len(self.unreadable)
            + len(self.duplicates)
            + self.waiting
            + self.ignored
        )


@dataclass(frozen=True)
class Added:
    """What became of one added file; `new` is False when its activity was already kept."""

    track: TrackFile
    new: bool


@dataclass
class _Recent:
    """What this process last saw in a folder, kept up to date by what it adds itself.

    A whole history arrives one file at a time. Looking through the folder and writing the index
    for each would make the thousandth file a hundred times slower than the tenth.
    """

    entries: dict[str, TrackFile]
    others: int
    looked: float = field(default_factory=time.monotonic)
    saved: float = field(default_factory=time.monotonic)


_RECENT: dict[Path, _Recent] = {}


def track_library() -> TrackLibrary:
    """The library of the loaded config: `tracks/` in the folder its store defaults to."""
    from immich_memories.config.loader import config_state_dir

    return TrackLibrary(config_state_dir() / TRACKS_FOLDER)


class TrackLibrary:
    """The folder of track files and its index."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lines = KeptLines(folder)

    def ensure_folder(self) -> None:
        """Make the folder, so there is somewhere to copy files to."""
        try:
            create_private_directory(self.folder)
        except OSError:
            raise TrackFolderClosed from None

    def refresh(
        self, *, budget_seconds: float | None = None, on_read: OnRead = lambda *_: None
    ) -> Listing:
        """Look at the folder, read what is new or changed, forget what is gone.

        With a budget, reading stops once it is spent and the rest is `waiting`: the next call
        goes on from there. `on_read` is told after each file it had to read.
        """
        saved_entries = self._read_index()
        recent = _RECENT.get(self.folder)
        known = {**saved_entries, **(recent.entries if recent else {})}
        deadline = None if budget_seconds is None else time.monotonic() + budget_seconds
        saved = time.monotonic()
        entries: list[TrackFile] = []
        waiting = read = 0
        closed: list[OSError] = []
        paths = sorted(self._files(closed.append))
        listed = [(*p, _still_true(known.get(p[1]), p[0])) for p in paths[:MAX_TRACK_FILES]]
        unread = sum(1 for _, _, entry in listed if entry is None)
        for path, name, entry in listed:
            if entry is None:
                if deadline is not None and read and time.monotonic() >= deadline:
                    waiting += 1
                    continue
                entry = _describe(path, name, self._lines)
                read += 1
                on_read(read, unread)
                if time.monotonic() - saved >= _SAVE_EVERY_S:
                    # What isn't reached yet keeps its old entry, so none is read twice.
                    self._write_index({**known, **{e.name: e for e in (*entries, entry)}}.values())
                    saved = time.monotonic()
            entries.append(entry)
        by_name = {entry.name: entry for entry in entries}
        if by_name != saved_entries:
            self._write_index(entries)
            self._lines.forget_all_but({entry.id for entry in entries})
        ignored = max(0, len(paths) - MAX_TRACK_FILES)
        _RECENT[self.folder] = _Recent(by_name, waiting + ignored)
        return replace(_listing(entries), waiting=waiting, ignored=ignored, closed=bool(closed))

    def has_files(self) -> bool:
        """Whether there is anything in the folder to look at."""
        return next(self._files(), None) is not None

    def add(self, payload: bytes, filename: str) -> Added:
        """Keep one file, unchanged. TrackUnreadable when it gives no route."""
        kind, recordings = read_track(payload)
        digest = hashlib.sha256(payload).hexdigest()
        spans = _spans(recordings)
        recent = self._recent()
        for kept in list(recent.entries.values()):
            same = kept.id == digest or (kept.spans and _same_activity(kept.spans, spans))
            if same and _still_true(kept, self.folder / kept.name):
                return Added(kept, new=False)
        if len(recent.entries) + recent.others >= MAX_TRACK_FILES:
            raise TrackLibraryFull
        packed = ".gz" if payload.startswith(b"\x1f\x8b") else ""
        name = f"{_safe_stem(filename)}-{digest[:12]}.{kind}{packed}"
        self.ensure_folder()
        self._keep(payload, self.folder / name)
        found = (self.folder / name).stat()
        entry = TrackFile(name, found.st_size, found.st_mtime_ns, digest, kind, spans)
        self._lines.keep(digest, recordings)
        recent.entries[name] = entry
        if time.monotonic() - recent.saved >= _SAVE_EVERY_S:
            self._write_index(list(recent.entries.values()))
            recent.saved = time.monotonic()
        return Added(entry, new=True)

    def _recent(self) -> _Recent:
        """What the folder holds, looked at no longer than a moment ago."""
        recent = _RECENT.get(self.folder)
        if recent is None or time.monotonic() - recent.looked > _LOOK_AGAIN_S:
            self.refresh(budget_seconds=_ADD_BUDGET_S)
            recent = _RECENT[self.folder]
        return recent

    def delete(self, track_id: str) -> int:
        """Remove every copy of one file from the folder; how many there were."""
        if _TRACK_ID.fullmatch(track_id) is None:
            return 0
        recent = _RECENT.get(self.folder)
        known = {**self._read_index(), **(recent.entries if recent else {})}
        removed: list[str] = []
        try:
            for path, name in list(self._files()):
                entry = _still_true(known.get(name), path) or _describe(path, name, self._lines)
                if entry.id == track_id:
                    path.unlink(missing_ok=True)
                    removed.append(name)
        except PermissionError:
            raise TrackFolderClosed from None
        finally:
            if removed:
                # What the index says of the file goes with it, and so does the room it took.
                left = [entry for name, entry in known.items() if name not in removed]
                self._write_index(left)
                self._lines.forget_all_but({entry.id for entry in left})
                _RECENT.pop(self.folder, None)
        return len(removed)

    def recordings(self, track: TrackFile) -> tuple[Recording, ...]:
        """The recordings of one listed file. TrackUnreadable when it changed or went away."""
        payload = _payload(self.folder / track.name)
        if hashlib.sha256(payload).hexdigest() != track.id:
            raise TrackUnreadable(TrackProblem.NO_ACCESS)
        return self._lines.get(track.id) or self._lines.keep(track.id, read_track(payload)[1])

    def _files(
        self, on_closed: Callable[[OSError], object] | None = None
    ) -> Iterator[tuple[Path, str]]:
        """Track files by suffix, folders included; hidden files and links are left alone.

        `on_closed` is told of every folder that can't be opened.
        """

        def closed(error: OSError) -> None:
            if on_closed is not None and not isinstance(error, FileNotFoundError):
                on_closed(error)

        for current, folders, names in os.walk(self.folder, followlinks=False, onerror=closed):
            folders[:] = [name for name in folders if not name.startswith(".")]
            for name in names:
                path = Path(current) / name
                if not is_track_name(name):
                    continue
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                except OSError as error:
                    closed(error)
                    break
                yield path, path.relative_to(self.folder).as_posix()

    def _keep(self, payload: bytes, path: Path) -> None:
        """Write the whole file or nothing: a scan running meanwhile never sees half of it."""
        try:
            handle, temporary = tempfile.mkstemp(prefix=".upload-", dir=self.folder)
        except PermissionError:
            raise TrackFolderClosed from None
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(payload)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _read_index(self) -> dict[str, TrackFile]:
        try:
            saved = json.loads((self.folder / INDEX_FILE).read_text())
            if saved["version"] != INDEX_VERSION:
                return {}
            return {entry["name"]: _from_json(entry) for entry in saved["files"]}
        # WHY: the index only saves time. Whatever is wrong with it, the files say it all again.
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _write_index(self, entries: Iterable[TrackFile]) -> None:
        saved = {"version": INDEX_VERSION, "files": [asdict(entry) for entry in entries]}
        # A folder mounted read-only still works; its files are read again next time.
        with suppress(OSError):
            write_secret_file(self.folder / INDEX_FILE, json.dumps(saved))


def _from_json(entry: dict[str, Any]) -> TrackFile:
    return TrackFile(
        name=entry["name"],
        size=entry["size"],
        modified_ns=entry["modified_ns"],
        id=entry["id"],
        kind=TrackKind(entry["kind"]) if entry["kind"] else None,
        spans=tuple(_span_from_json(span) for span in entry["spans"]),
        problem=TrackProblem(entry["problem"]) if entry["problem"] else None,
    )


def _span_from_json(span: dict[str, Any]) -> Span:
    typed: dict[str, Any] = {name: (*span[name],) for name in ("origin", "finish", "farthest")}
    typed["length_by"] = Source(span["length_by"])
    return Span(**(span | typed))


def _still_true(entry: TrackFile | None, path: Path) -> TrackFile | None:
    """The remembered entry, unless the file changed or could not be opened last time."""
    if entry is None or entry.problem is TrackProblem.NO_ACCESS:
        return None
    try:
        found = path.stat()
    except OSError:
        return None
    return entry if (entry.size, entry.modified_ns) == (found.st_size, found.st_mtime_ns) else None


def _payload(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_TRACK_BYTES + 1)
    except OSError:
        raise TrackUnreadable(TrackProblem.NO_ACCESS) from None


def _describe(path: Path, name: str, lines: KeptLines) -> TrackFile:
    size = modified = 0
    with suppress(OSError):
        found = path.stat()
        size, modified = found.st_size, found.st_mtime_ns
    entry = TrackFile(name=name, size=size, modified_ns=modified, id="")
    try:
        payload = _payload(path)
        entry = replace(entry, id=hashlib.sha256(payload).hexdigest())
        kind, recordings = read_track(payload)
    except TrackUnreadable as refused:
        return replace(entry, problem=refused.problem)
    lines.keep(entry.id, recordings)
    return replace(entry, kind=kind, spans=_spans(recordings))


def _spans(recordings: Iterable[Recording]) -> tuple[Span, ...]:
    return tuple(_span(recording) for recording in recordings)


def _span(recording: Recording) -> Span:
    line = recording.line
    way = way_of(line, walked=on_foot(recording.sport), total=recording.totals.metres)
    farthest = int(line.metres_from(line.latitudes[0], line.longitudes[0]).argmax())

    def place(at: int) -> Place:
        return (
            round(float(line.latitudes[at]), _PLACE_DECIMALS),
            round(float(line.longitudes[at]), _PLACE_DECIMALS),
        )

    return Span(
        start=line.start,
        end=line.end,
        metres=round(way.metres, 1),
        sport=recording.sport,
        detail=recording.detail,
        climb=None if recording.climb is None else round(recording.climb),
        length_by=way.source,
        timer=recording.totals.seconds,
        origin=place(0),
        finish=place(-1),
        farthest=place(farthest),
    )


def _same_activity(one: tuple[Span, ...], other: tuple[Span, ...]) -> bool:
    return len(one) == len(other) and all(
        abs(a.start - b.start) <= _SAME_MOMENT_S
        and abs(a.end - b.end) <= _SAME_MOMENT_S
        and abs(a.metres - b.metres) <= _SAME_LENGTH * max(a.metres, b.metres)
        and all(abs(x - y) <= _SAME_PLACE_DEGREES for x, y in zip(a.origin, b.origin, strict=True))
        for a, b in zip(one, other, strict=True)
    )


def _listing(entries: Iterable[TrackFile]) -> Listing:
    """Each activity once. Of two files that hold it, the device's own format is kept."""
    order = list(TrackKind)
    usable: list[TrackFile] = []
    unreadable: list[TrackFile] = []
    for entry in entries:
        (usable if entry.kind is not None else unreadable).append(entry)
    usable.sort(key=lambda e: (order.index(e.kind or TrackKind.GPX), e.name))
    kept: list[TrackFile] = []
    by_minute: dict[int, list[TrackFile]] = {}
    duplicates: list[TrackFile] = []
    for entry in usable:
        minute = int(entry.spans[0].start // 60)
        nearby = [e for m in (minute - 1, minute, minute + 1) for e in by_minute.get(m, ())]
        if any(e.id == entry.id or _same_activity(e.spans, entry.spans) for e in nearby):
            duplicates.append(entry)
            continue
        kept.append(entry)
        by_minute.setdefault(minute, []).append(entry)
    kept.sort(key=lambda e: (e.spans[0].start, e.name))
    return Listing(tuple(kept), tuple(unreadable), tuple(duplicates))


def _safe_stem(filename: str) -> str:
    """A name for the folder: the owner's, without anything that could mean a path."""
    name = re.split(r"[/\\]", filename)[-1]
    stem = _TRACK_NAME.sub("", name) if is_track_name(name) else name.rpartition(".")[0] or name
    stem = unicodedata.normalize("NFC", stem)
    cleaned = re.sub(r"[^\w-]+", "-", stem).strip("-_")
    return cleaned[:60].rstrip("-_") or "track"
