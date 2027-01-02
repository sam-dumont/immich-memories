"""What the store remembers of the track folders, so a film or a page never opens a file.

Every write is one short transaction that no other write to these tables overlaps: SQLite's own
write lock, and a lock of ours held to the end of the transaction on PostgreSQL. An upload in the
middle of a scan, or two processes that read the same file, therefore end in one row.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from immich_memories.db import Store, upsert
from immich_memories.db.tables import track_files as files
from immich_memories.db.tables import track_folders as folders
from immich_memories.db.tables import track_lines, tracks
from immich_memories.db.tables import track_recordings as recorded
from immich_memories.store.batches import id_in, in_chunks
from immich_memories.tracks.files import FolderState, Span
from immich_memories.tracks.reading import TrackKind, TrackProblem

# Raise it when `read_track` starts to read a file differently: every file is then read again.
# 2: the power of a ride.
# 4: check the recording before counting its climb and distance.
# 5: check the device climb against the recorded heights.
# 6: check device climb against a smoothed profile before trusting noisy heights.
# 7: check sustained speed by sport and cap the climb missing between points.
# 8: keep the recorded sport's speed limit even when the average rules out that sport.
# 9: prefer Stryd on runs and keep heart rate across recording pauses.
READER_VERSION = 9
_WRITE_LOCK_CLASS = 871_0022


@dataclass(frozen=True)
class Seen:
    """How a file looked: a change of either means its content may have changed."""

    size: int
    modified_ns: int


@dataclass(frozen=True)
class Known(Seen):
    """What the store has about a file of a folder."""

    away: bool = False


@dataclass(frozen=True)
class Look:
    """What one look at a folder found; `closed` are the folders inside it that can't be opened."""

    state: FolderState
    files: Mapping[str, Seen] = field(default_factory=dict, repr=False)
    closed: tuple[str, ...] = field(default=(), repr=False)
    ignored: int = 0

    def says_deleted(self, name: str) -> bool:
        """Whether a file that wasn't found is gone, and not only out of sight."""
        if self.state not in (FolderState.OPEN, FolderState.PARTLY):
            return False
        return not any(name.startswith(f"{folder}/") for folder in self.closed)


@dataclass(frozen=True)
class Waiting(Seen):
    """A file that is still to be read, and since when it looks like this."""

    folder: str = field(repr=False)
    name: str = field(repr=False)
    noticed_at: float = 0.0


@dataclass(frozen=True)
class Read:
    """What reading a file gave. Only `id` is set for content that was read before."""

    id: str
    kind: TrackKind | None = None
    problem: TrackProblem | None = None
    spans: tuple[Span, ...] = ()
    lines: bytes = field(default=b"", repr=False)

    @property
    def is_new(self) -> bool:
        return self.kind is not None or self.problem is not None


class TrackIndex:
    """The writing side: what a scan, an upload and a deletion change."""

    def __init__(self, store: Store) -> None:
        self._store = store

    @contextmanager
    def _write(self) -> Iterator[Connection]:
        with self._store.begin() as connection:
            if self._store.dialect_name == "postgresql":
                name = f"{self._store.location.schema}:tracks"
                key = sa.literal(_WRITE_LOCK_CLASS), sa.func.hashtext(name)
                connection.execute(sa.select(sa.func.pg_advisory_xact_lock(*key)))
            yield connection

    def known(self, folder: str) -> dict[str, Known]:
        """Every remembered file of a folder, by its name."""
        columns = (files.c.name, files.c.size, files.c.modified_ns, files.c.away)
        with self._store.connect() as connection:
            rows = connection.execute(sa.select(*columns).where(files.c.folder == folder))
            return {name: Known(size, modified, away) for name, size, modified, away in rows}

    def saw(self, folder: str, look: Look, before: Mapping[str, Known], now: float) -> None:
        """Write down what changed between `before` and this look.

        `before` was read before the look began: a file that isn't in it came in meanwhile, by an
        upload say, and its absence from the look says nothing.
        """
        there = look.files
        gone = [name for name in before if name not in there]
        deleted = [name for name in gone if look.says_deleted(name)]
        lost = [n for n in gone if not (look.says_deleted(n) or before[n].away)]
        back = [name for name in there if name in before and before[name].away]
        new = [name for name in there if name not in before]
        changed = [
            name
            for name, seen in there.items()
            if (was := before.get(name)) and (was.size, was.modified_ns) != _looks(seen)
        ]
        row = {"path": folder, "state": look.state, "ignored": look.ignored, "looked_at": now}
        with self._write() as connection:
            upsert(connection, folders, [row], ["path"])
            key = ["folder", "name"]
            for names, update in ((new, []), (changed, None)):
                rows = [_waiting_row(folder, name, there[name], now) for name in names]
                upsert(connection, files, rows, key, update=update)
            _set_away(connection, folder, lost, away=True)
            _set_away(connection, folder, back, away=False)
            _delete(connection, folder, deleted)

    def to_read(self, paths: Sequence[str]) -> list[Waiting]:
        """The files to read: new, changed or not opened last time, and after them those an older
        version read, which are of use as they are."""
        columns = (
            files.c.size,
            files.c.modified_ns,
            files.c.folder,
            files.c.name,
            files.c.noticed_at,
        )
        with self._store.connect() as connection:
            rows = connection.execute(
                sa.select(*columns)
                .select_from(files.outerjoin(tracks, tracks.c.id == files.c.track_id))
                .where(
                    files.c.folder.in_(paths),
                    files.c.away.is_(False),
                    sa.or_(files.c.track_id.is_(None), tracks.c.reader != READER_VERSION),
                )
                .order_by(
                    files.c.track_id.is_not(None),
                    files.c.noticed_at,
                    files.c.folder,
                    files.c.name,
                )
            )
            return [Waiting(*row) for row in rows]

    def has_read(self, track_id: str) -> bool:
        """Whether this content was read before, in whichever file."""
        with self._store.connect() as connection:
            return _is_kept(connection, track_id)

    def keep(self, file: Waiting, read: Read | None) -> None:
        """Say what a waiting file holds; `read` is None when it can't be opened.

        Nothing is said of a file that changed or went away since it was found waiting.
        """
        with self._write() as connection:
            if connection.execute(sa.select(files.c.name).where(_is(file))).first() is None:
                return
            if read is not None:
                if read.is_new:
                    _keep_track(connection, read)
                elif not _is_kept(connection, read.id):
                    # Its other copy was deleted this very moment: it stays waiting.
                    return
            values = {"track_id": read.id if read else None, "no_access": read is None}
            connection.execute(sa.update(files).where(_is(file)).values(values))

    def add(self, file: Waiting, read: Read) -> None:
        """Remember a file the app just wrote itself."""
        row = _waiting_row(file.folder, file.name, file, file.noticed_at) | {"track_id": read.id}
        # The first upload can come before the first look.
        folder = {"path": file.folder, "state": FolderState.OPEN, "ignored": 0, "looked_at": 0.0}
        with self._write() as connection:
            upsert(connection, folders, [folder], ["path"], update=[])
            _keep_track(connection, read)
            upsert(connection, files, [row], ["folder", "name"])

    def forget(self, folder: str, names: Sequence[str]) -> None:
        """Remove files that are gone, and whatever only they gave."""
        with self._write() as connection:
            _delete(connection, folder, names)
            _forget_orphans(connection)

    def tidy(self, paths: Sequence[str]) -> None:
        """Remove what belongs to no folder of the setting, and tracks no file holds any more."""
        others = folders.c.path.not_in(paths)
        with self._store.connect() as connection:
            checks = (sa.select(folders.c.path).where(others), _ORPHANS)
            if not any(connection.execute(check.limit(1)).first() for check in checks):
                return
        with self._write() as connection:
            connection.execute(sa.delete(folders).where(others))
            _forget_orphans(connection)

    def names_of(self, folder: str, track_id: str) -> list[str]:
        """Every copy of one content in one folder."""
        copies = sa.and_(files.c.folder == folder, files.c.track_id == track_id)
        with self._store.connect() as connection:
            return list(connection.execute(sa.select(files.c.name).where(copies)).scalars())

    def lines(self, track_id: str) -> bytes | None:
        """The packed lines of one content."""
        query = sa.select(track_lines.c.lines).where(track_lines.c.track_id == track_id)
        with self._store.connect() as connection:
            return connection.execute(query).scalar()

    def mend_lines(self, track_id: str, lines: bytes) -> None:
        """Replace damaged lines."""
        with self._write() as connection:
            if _is_kept(connection, track_id):
                row = {"track_id": track_id, "lines": lines}
                upsert(connection, track_lines, [row], ["track_id"])


_ORPHANS = sa.select(tracks.c.id).where(
    ~sa.exists(sa.select(files.c.name).where(files.c.track_id == tracks.c.id))
)


def _looks(seen: Seen) -> tuple[int, int]:
    return seen.size, seen.modified_ns


def _is_kept(connection: Connection, track_id: str) -> bool:
    current = sa.and_(tracks.c.id == track_id, tracks.c.reader == READER_VERSION)
    return connection.execute(sa.select(tracks.c.id).where(current)).first() is not None


def _forget_orphans(connection: Connection) -> None:
    connection.execute(sa.delete(tracks).where(tracks.c.id.in_(_ORPHANS)))


def _waiting_row(folder: str, name: str, seen: Seen, now: float) -> dict[str, Any]:
    return {
        "folder": folder,
        "name": name,
        "size": seen.size,
        "modified_ns": seen.modified_ns,
        "noticed_at": now,
        "track_id": None,
        "no_access": False,
        "away": False,
    }


def _is(file: Waiting) -> sa.ColumnElement[bool]:
    """The row of this file, as long as the file is what it was."""
    return sa.and_(
        files.c.folder == file.folder,
        files.c.name == file.name,
        files.c.size == file.size,
        files.c.modified_ns == file.modified_ns,
    )


def _named(
    connection: Connection, folder: str, names: Sequence[str]
) -> Iterator[sa.ColumnElement[bool]]:
    for batch in in_chunks(connection, names):
        yield sa.and_(files.c.folder == folder, id_in(connection, files.c.name, batch))


def _set_away(connection: Connection, folder: str, names: Sequence[str], *, away: bool) -> None:
    for these in _named(connection, folder, names):
        connection.execute(sa.update(files).where(these).values(away=away))


def _delete(connection: Connection, folder: str, names: Sequence[str]) -> None:
    for these in _named(connection, folder, names):
        connection.execute(sa.delete(files).where(these))


def _keep_track(connection: Connection, read: Read) -> None:
    row = {"id": read.id, "kind": read.kind, "problem": read.problem, "reader": READER_VERSION}
    upsert(connection, tracks, [row], ["id"])
    connection.execute(sa.delete(recorded).where(recorded.c.track_id == read.id))
    rows = [_recording_row(read.id, number, span) for number, span in enumerate(read.spans)]
    if rows:
        connection.execute(sa.insert(recorded), rows)
        line = {"track_id": read.id, "lines": read.lines}
        upsert(connection, track_lines, [line], ["track_id"])


def _recording_row(track_id: str, number: int, span: Span) -> dict[str, Any]:
    (south, west), (north, east) = span.box
    return {
        "track_id": track_id,
        "number": number,
        "started": span.start,
        "ended": span.end,
        "sport": span.sport,
        "detail": span.detail,
        "metres": span.metres,
        "length_by": span.length_by,
        "climb": span.climb,
        "timer": span.timer,
        "origin_lat": span.origin[0],
        "origin_lon": span.origin[1],
        "finish_lat": span.finish[0],
        "finish_lon": span.finish[1],
        "farthest_lat": span.farthest[0],
        "farthest_lon": span.farthest[1],
        "south": south,
        "west": west,
        "north": north,
        "east": east,
    }
