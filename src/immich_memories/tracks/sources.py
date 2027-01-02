"""The track files in what somebody hands over at once: files, folders, zip files.

Each is read when it is its turn and no further than the size limit, so a folder of years costs
no more memory than one file, and neither does a zip made to unfold into gigabytes.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path, PurePosixPath

from immich_memories.tracks.files import is_track_name
from immich_memories.tracks.reading import MAX_TRACK_BYTES, TrackProblem, TrackUnreadable

Payload = tuple[str, Callable[[], bytes]]
MAX_ZIP_MEMBERS = 10_000


def payloads_in(sources: Iterable[Path]) -> Iterator[Payload]:
    """Every track file with a way to read it. A file named by itself is taken whatever it is."""
    for source in sources:
        if source.is_dir():
            for path in sorted(source.rglob("*")):
                if is_track_name(path.name) and path.is_file() and not path.is_symlink():
                    yield path.name, partial(_read_file, path)
        elif source.suffix.lower() == ".zip":
            yield from _in_zip(source)
        else:
            yield source.name, partial(_read_file, source)


def _read_file(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_TRACK_BYTES + 1)
    except OSError:
        raise TrackUnreadable(TrackProblem.NO_ACCESS) from None


def downloaded_track(data: bytes) -> bytes:
    """Garmin wraps a recording in a zip. Read its first track without extracting any paths."""
    if not data.startswith(b"PK"):
        return data
    for _, read in _in_zip(io.BytesIO(data)):
        return read()
    return _damaged()


def _in_zip(source: Path | io.BytesIO) -> Iterator[Payload]:
    try:
        archive = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile):
        yield getattr(source, "name", "archive"), _damaged
        return
    with archive:
        # Only the last part of a member's name is used: a path in it leads nowhere.
        members = ((PurePosixPath(info.filename).name, info) for info in archive.infolist())
        tracks = [
            (name, info) for name, info in members if is_track_name(name) and not info.is_dir()
        ]
        for name, info in tracks[:MAX_ZIP_MEMBERS]:
            yield name, partial(_read_member, archive, info)


def _damaged() -> bytes:
    raise TrackUnreadable(TrackProblem.DAMAGED)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        with archive.open(info) as handle:
            return handle.read(MAX_TRACK_BYTES + 1)
    # WHY: zlib.error and the errors for a password or an unknown compression share no base.
    except Exception:  # noqa: BLE001
        return _damaged()
