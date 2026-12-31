"""The track files the app reads, and what is known about each without reading it again.

Its own folder is `tracks/` beside the store's default place, on the app's data volume: an upload
and a file copied there by hand end up the same. The setting `tracks.folders` names more of them,
which the app only reads. The originals are the owner's: nothing here or in any cache cleanup
changes or removes one, except a deletion the owner asked for, in the app's own folder.

The store remembers when and where each recording took place and its exact line, so a film opens
no file. A scan (`scanning.py`) keeps that up to date.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import sqlalchemy as sa

from immich_memories.db import Store, open_store
from immich_memories.db.leases import Lease, LeaseHeldError
from immich_memories.security import create_private_directory
from immich_memories.tracks import scanning
from immich_memories.tracks.files import Listing, TrackFile, TrackFolder, without_suffix
from immich_memories.tracks.index import Read, TrackIndex, Waiting
from immich_memories.tracks.kept_files import KeptFiles
from immich_memories.tracks.kept_lines import packed, unpacked
from immich_memories.tracks.reading import (
    Recording,
    TrackProblem,
    TrackUnreadable,
    read_track,
)
from immich_memories.tracks.scanning import OnRead, Scan, read_of

logger = logging.getLogger(__name__)

TRACKS_FOLDER = "tracks"
_LEASE = "tracks-scan"
# What `tracks scan` exits with when another scan is running: come back later.
SCAN_RUNNING_EXIT = 75
_LOCK_FILE = ".tracks-scan.lock"
# A film looks for new files no longer than this, and goes on with what is known.
_FILM_WAITS_S = 10.0
_TRACK_ID = re.compile(r"[0-9a-f]{64}")


class TrackLibraryFull(Exception):
    """The folders already hold as many files as the app reads."""


class TrackFolderClosed(Exception):
    """The app has no permission to write in its folder."""


class ScanRunning(Exception):
    """Another process, or another thread of this one, is scanning the folders."""


@dataclass(frozen=True)
class Added:
    """What became of one added file; `new` is False when its activity was already kept."""

    track: TrackFile
    new: bool


def track_library() -> TrackLibrary:
    """The library of the loaded config: its own `tracks/`, and the folders of the setting."""
    from immich_memories.config.loader import config_state_dir, get_config

    return TrackLibrary(config_state_dir() / TRACKS_FOLDER, get_config().tracks.folder_paths)


class TrackLibrary:
    """The folders of track files, and what the store knows of them.

    `also` are the folders the app only reads. The store is the configured one unless given.
    """

    def __init__(
        self,
        folder: Path,
        also: Sequence[Path] = (),
        *,
        store: Store | None = None,
    ) -> None:
        self.folder = folder
        self._folders = [folder, *also]
        self._given = store

    # WHY only when asked: building a library must not open the store.
    @cached_property
    def _store(self) -> Store:
        return self._given or open_store()

    @cached_property
    def _index(self) -> TrackIndex:
        return TrackIndex(self._store)

    @cached_property
    def kept(self) -> KeptFiles:
        """What the store knows of the files, without a look at the folders."""
        return KeptFiles(self._store, [str(folder) for folder in self._folders])

    def ensure_folder(self) -> None:
        """Make the app's own folder, so there is somewhere to copy files to."""
        try:
            create_private_directory(self.folder)
        except OSError:
            raise TrackFolderClosed from None

    def scan(
        self,
        *,
        until: float | None = None,
        on_read: OnRead = lambda *_: None,
        reads: bool = True,
    ) -> None:
        """Look at every folder now and read what is new or changed. ScanRunning when one is.

        `on_read` is told after each file. `until`, on the monotonic clock, ends it early; the
        rest stays waiting, as everything new does without `reads`.
        """
        try:
            with Lease(_LEASE, self._lock_path(), self._store):
                Scan(self._index, self._folders, until, on_read).run(reads=reads)
        except LeaseHeldError:
            raise ScanRunning from None

    def _lock_path(self) -> Path:
        # Every process with this SQLite file has to agree on it.
        database = self._store.location.sqlite_path
        return (database or self.folder).parent / _LOCK_FILE

    def fetch_lease(self, source: str) -> Lease:
        """Only one cut at a time asks the same service for files."""
        self.ensure_folder()
        return Lease(f"tracks-fetch-{source}", self.folder / f".fetch-{source}.lock", self._store)

    def refresh(self) -> Listing:
        """What the folders hold, after a short scan.

        Never waits long: what isn't read in time is `waiting`, and a scan that is running or
        fails leaves the answer at what is known.
        """
        try:
            self.scan(until=time.monotonic() + _FILM_WAITS_S)
        except ScanRunning:
            pass
        # WHY: only the kind of error is told: its message could hold a path.
        except (OSError, sa.exc.SQLAlchemyError) as error:
            logger.warning("New track files were not looked for: %s", type(error).__name__)
        return self.kept.listing()

    def folders(self) -> list[TrackFolder]:
        """Each folder as it was at the last look, the app's own first."""
        return self.kept.folders()

    def add(self, payload: bytes, filename: str) -> Added:
        """Keep one file, unchanged. TrackUnreadable when it gives no route."""
        digest = hashlib.sha256(payload).hexdigest()
        read = read_of(payload, digest)
        if read.problem is not None:
            raise TrackUnreadable(read.problem)
        for same in self.kept.holding(digest, read.spans):
            if same.folder != str(self.folder) or (self.folder / same.name).is_file():
                return Added(same, new=False)
            # Removed by hand since the last look.
            self._index.forget(same.folder, [same.name])
        if self.kept.count() >= scanning.MAX_TRACK_FILES:
            raise TrackLibraryFull
        return Added(self._keep(payload, filename, read), new=True)

    def _keep(self, payload: bytes, filename: str, read: Read) -> TrackFile:
        suffix = ".gz" if payload.startswith(b"\x1f\x8b") else ""
        name = f"{_safe_stem(filename)}-{read.id[:12]}.{read.kind}{suffix}"
        self.ensure_folder()
        self._write(payload, self.folder / name)
        found = (self.folder / name).stat()
        file = Waiting(
            found.st_size, found.st_mtime_ns, str(self.folder), name, noticed_at=time.time()
        )
        self._index.add(file, read)
        return TrackFile(
            name, file.size, file.modified_ns, read.id, read.kind, read.spans, folder=file.folder
        )

    def delete(self, track_id: str) -> int:
        """Remove every copy of one file from the app's own folder; how many there were."""
        if _TRACK_ID.fullmatch(track_id) is None:
            return 0
        folder = str(self.folder)
        removed: list[str] = []
        try:
            for name in self._index.names_of(folder, track_id):
                (self.folder / name).unlink(missing_ok=True)
                removed.append(name)
        except PermissionError:
            raise TrackFolderClosed from None
        finally:
            # What the store says of the file goes with it.
            if removed:
                self._index.forget(folder, removed)
        return len(removed)

    def recordings(self, track: TrackFile) -> tuple[Recording, ...]:
        """The recordings of one listed file. TrackUnreadable when there is no way to them."""
        kept = self._index.lines(track.id)
        if kept is not None and (recordings := unpacked(kept)) is not None:
            return recordings
        return self._from_the_original(track)

    def _from_the_original(self, track: TrackFile) -> tuple[Recording, ...]:
        try:
            payload = (Path(track.folder) / track.name).read_bytes()
        except OSError:
            raise TrackUnreadable(TrackProblem.NO_ACCESS) from None
        if hashlib.sha256(payload).hexdigest() != track.id:
            raise TrackUnreadable(TrackProblem.NO_ACCESS)
        recordings = tuple(read_track(payload)[1])
        self._index.mend_lines(track.id, packed(recordings))
        return recordings

    def _write(self, payload: bytes, path: Path) -> None:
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


def _safe_stem(filename: str) -> str:
    """A name for the folder: the owner's, without anything that could mean a path."""
    stem = without_suffix(re.split(r"[/\\]", filename)[-1])
    cleaned = re.sub(r"[^\w-]+", "-", unicodedata.normalize("NFC", stem)).strip("-_")
    return cleaned[:60].rstrip("-_") or "track"
