"""What a film and the page ask the store about track files. Nothing here opens a file."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from immich_memories.db import Store
from immich_memories.db.tables import track_files as files
from immich_memories.db.tables import track_folders as folders
from immich_memories.db.tables import track_recordings as recorded
from immich_memories.db.tables import tracks
from immich_memories.tracks.files import (
    SAME_MOMENT_S,
    FolderState,
    Listing,
    Span,
    TrackFile,
    TrackFolder,
    each_once,
    same_activity,
)
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.reading import TrackKind, TrackProblem

_FIRST_OF_FILE = sa.and_(recorded.c.track_id == files.c.track_id, recorded.c.number == 0)
_WAS_READ = sa.or_(files.c.track_id.is_not(None), files.c.no_access)


@dataclass(frozen=True)
class Page:
    """Some of the files, newest first, and how many there are."""

    # Each with whether another file already gives its activity.
    files: tuple[tuple[TrackFile, bool], ...]
    total: int


class KeptFiles:
    """The files of some folders; the first folder is the app's own."""

    def __init__(self, store: Store, paths: Sequence[str]) -> None:
        self._store = store
        self._paths = list(paths)

    @property
    def _there(self) -> sa.ColumnElement[bool]:
        return sa.and_(files.c.folder.in_(self._paths), files.c.away.is_(False))

    def folders(self) -> list[TrackFolder]:
        """What the last look found in each folder."""
        counts = sa.select(files.c.folder, files.c.away, sa.func.count()).group_by(
            files.c.folder, files.c.away
        )
        looks = sa.select(folders.c.path, folders.c.state, folders.c.looked_at)
        with self._store.connect() as connection:
            counted = {
                (path, away): count
                for path, away, count in connection.execute(
                    counts.where(files.c.folder.in_(self._paths))
                )
            }
            looked = {
                path: (FolderState(state), at or None)
                for path, state, at in connection.execute(
                    looks.where(folders.c.path.in_(self._paths))
                )
            }
        found = []
        for number, path in enumerate(self._paths):
            state, at = looked.get(path, (None, None))
            there, away = (counted.get((path, gone), 0) for gone in (False, True))
            found.append(TrackFolder(path, not number, state, at, there, away))
        return found

    def listing(self) -> Listing:
        """Every file that is there, each activity once."""
        with self._store.connect() as connection:
            entries = _entries(connection, self._there)
        waiting, ignored, away = self.unused()
        return replace(each_once(entries), waiting=waiting, ignored=ignored, away=away)

    def unused(self) -> tuple[int, int, int]:
        """Files still to be read, files past the limit, files of a folder that is not there."""
        with self._store.connect() as connection:
            waiting, away = connection.execute(
                sa.select(
                    _count_of(sa.and_(files.c.away.is_(False), ~_WAS_READ)),
                    _count_of(files.c.away),
                ).where(files.c.folder.in_(self._paths))
            ).one()
            ignored = connection.execute(
                sa.select(sa.func.coalesce(sa.func.sum(folders.c.ignored), 0)).where(
                    folders.c.path.in_(self._paths)
                )
            ).scalar_one()
        return waiting, int(ignored), away

    def page(
        self, *, offset: int, limit: int, year: int | None = None, sport: str | None = None
    ) -> Page:
        """Some of the files that were read, newest activity first, then the unusable ones."""
        wanted = [self._there, _WAS_READ]
        if year is not None:
            first, after = (datetime(y, 1, 1, tzinfo=UTC).timestamp() for y in (year, year + 1))
            wanted += [recorded.c.started >= first, recorded.c.started < after]
        if sport is not None:
            wanted.append(recorded.c.sport == sport)
        joined = files.outerjoin(recorded, _FIRST_OF_FILE)
        rows = (
            sa.select(files.c.folder, files.c.name)
            .select_from(joined)
            .where(*wanted)
            .order_by(recorded.c.started.desc().nulls_last(), files.c.name, files.c.folder)
            .offset(offset)
            .limit(limit)
        )
        with self._store.connect() as connection:
            total = connection.execute(
                sa.select(sa.func.count()).select_from(joined).where(*wanted)
            ).scalar_one()
            keys = [(folder, name) for folder, name in connection.execute(rows)]
            on_page = sa.tuple_(files.c.folder, files.c.name).in_(keys)
            entries = {_key(entry): entry for entry in _entries(connection, on_page)}
            starts = [entry.spans[0].start for entry in entries.values() if entry.spans]
            nearby = _entries(connection, self._there, _starts_near(starts)) if starts else []
        twice = {_key(entry) for entry in each_once(nearby).duplicates}
        return Page(tuple((entries[key], key in twice) for key in keys if key in entries), total)

    def years_and_sports(self) -> tuple[list[int], list[str]]:
        """What the list can be narrowed to: from the newest year to the oldest, and each sport."""
        joined = files.join(recorded, _FIRST_OF_FILE)
        ends = sa.func.max(recorded.c.started), sa.func.min(recorded.c.started)
        named = sa.select(recorded.c.sport).distinct().where(self._there, recorded.c.sport != "")
        with self._store.connect() as connection:
            newest, oldest = connection.execute(
                sa.select(*ends).select_from(joined).where(self._there)
            ).one()
            sports = list(
                connection.execute(named.select_from(joined).order_by(recorded.c.sport)).scalars()
            )
        if newest is None:
            return [], sports
        last, first = (datetime.fromtimestamp(at, tz=UTC).year for at in (newest, oldest))
        return list(range(last, first - 1, -1)), sports

    def holding(self, track_id: str, spans: tuple[Span, ...]) -> list[TrackFile]:
        """The files that hold the same content, or the same activity in another format."""
        same = sa.or_(files.c.track_id == track_id, _starts_near([s.start for s in spans[:1]]))
        with self._store.connect() as connection:
            entries = _entries(connection, self._there, same)
        return [e for e in entries if e.id == track_id or same_activity(e.spans, spans)]

    def has_unread(self, *, also_closed: bool) -> bool:
        """Whether any file is still to be read, or `also_closed` to be tried again."""
        waits = files.c.track_id.is_(None) if also_closed else ~_WAS_READ
        query = sa.select(files.c.name).where(self._there, waits).limit(1)
        with self._store.connect() as connection:
            return connection.execute(query).first() is not None

    def count(self) -> int:
        """How many files are there."""
        with self._store.connect() as connection:
            query = sa.select(sa.func.count()).select_from(files).where(self._there)
            return int(connection.execute(query).scalar_one())


def _key(entry: TrackFile) -> tuple[str, str]:
    return entry.folder, entry.name


def _count_of(which: sa.ColumnElement[bool]) -> sa.ColumnElement[int]:
    return sa.func.coalesce(sa.func.sum(sa.case((which, 1), else_=0)), 0)


def _starts_near(starts: Iterable[float]) -> sa.ColumnElement[bool]:
    """Files whose first recording starts when one of these does, give or take."""
    near = [
        recorded.c.started.between(start - SAME_MOMENT_S, start + SAME_MOMENT_S) for start in starts
    ]
    query = sa.select(recorded.c.track_id).where(recorded.c.number == 0, sa.or_(sa.false(), *near))
    return files.c.track_id.in_(query)


def _entries(connection: Connection, *which: sa.ColumnElement[bool]) -> list[TrackFile]:
    """The files that match and were read, with their recordings."""
    rows = connection.execute(
        sa.select(
            files.c.folder,
            files.c.name,
            files.c.size,
            files.c.modified_ns,
            files.c.track_id,
            tracks.c.kind,
            tracks.c.problem,
            *(column for column in recorded.c if column.name != "track_id"),
        )
        .select_from(
            files.outerjoin(tracks, tracks.c.id == files.c.track_id).outerjoin(
                recorded, recorded.c.track_id == files.c.track_id
            )
        )
        .where(_WAS_READ, *which)
        .order_by(files.c.folder, files.c.name, recorded.c.number)
    )
    found: dict[tuple[str, str], TrackFile] = {}
    spans: dict[tuple[str, str], list[Span]] = {}
    for row in rows:
        key = (row.folder, row.name)
        if key not in found:
            found[key] = _file(row)
        if row.number is not None:
            spans.setdefault(key, []).append(_span(row))
    return [replace(entry, spans=tuple(spans.get(key, ()))) for key, entry in found.items()]


def _file(row: Any) -> TrackFile:
    problem = TrackProblem(row.problem) if row.problem else None
    return TrackFile(
        name=row.name,
        size=row.size,
        modified_ns=row.modified_ns,
        id=row.track_id or "",
        kind=TrackKind(row.kind) if row.kind else None,
        problem=problem if row.track_id else TrackProblem.NO_ACCESS,
        folder=row.folder,
    )


def _span(row: Any) -> Span:
    return Span(
        start=row.started,
        end=row.ended,
        metres=row.metres,
        sport=row.sport,
        detail=row.detail,
        climb=row.climb,
        length_by=Source(row.length_by),
        timer=row.timer,
        origin=(row.origin_lat, row.origin_lon),
        finish=(row.finish_lat, row.finish_lon),
        farthest=(row.farthest_lat, row.farthest_lon),
        box=((row.south, row.west), (row.north, row.east)),
    )
