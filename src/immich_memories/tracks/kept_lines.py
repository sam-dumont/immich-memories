"""The lines of files already read, so that a film doesn't parse the same originals again.

`.lines/` beside the originals holds one small file each, as private as they are. It only saves
time: anything missing or wrong there is read from the original and written again.
"""

from __future__ import annotations

import io
import json
import os
import zipfile
import zlib
from collections.abc import Collection, Iterable, Sequence
from contextlib import suppress
from dataclasses import astuple
from pathlib import Path
from typing import Any

import numpy as np

from immich_memories.security import create_private_directory
from immich_memories.tracks.line import Line
from immich_memories.tracks.reading import Recording, Totals

LINES_FOLDER = ".lines"
# Raise it when a file is read, or kept here, differently.
_VERSION = 2
# Milliseconds, a centimetre of ground, a centimetre of height. No device measures finer.
_UNITS = {"times": 1e3, "latitudes": 1e7, "longitudes": 1e7, "altitudes": 1e2}
_UNKNOWN = np.iinfo(np.int64).min


class KeptLines:
    """The folder of lines beside a folder of tracks."""

    def __init__(self, tracks: Path) -> None:
        self._folder = tracks / LINES_FOLDER

    def get(self, track_id: str) -> tuple[Recording, ...] | None:
        """The recordings of a file, or None when it has to be read."""
        try:
            with np.load(self._path(track_id), allow_pickle=False) as kept:
                names = json.loads(str(kept["names"]))
                return tuple(
                    _recording(_line_from(kept[f"line{n}"]), said) for n, said in enumerate(names)
                )
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile, zlib.error):
            return None

    def keep(self, track_id: str, recordings: Iterable[Recording]) -> tuple[Recording, ...]:
        """Write the recordings down, and give them as they will be read back."""
        packed = [
            (_rows_of(r.line), (r.sport, r.detail, r.climb, astuple(r.totals))) for r in recordings
        ]
        lines = {f"line{n}": rows for n, (rows, _) in enumerate(packed)}
        content = io.BytesIO()
        names = np.array(json.dumps([said for _, said in packed]))
        np.savez_compressed(content, allow_pickle=False, names=names, **lines)
        # A folder mounted read-only still works; its files are parsed for every film.
        with suppress(OSError):
            create_private_directory(self._folder)
            temporary = self._folder / f"{track_id}.{os.getpid()}.part"
            temporary.write_bytes(content.getvalue())
            temporary.chmod(0o600)
            temporary.replace(self._path(track_id))
        return tuple(_recording(_line_from(rows), said) for rows, said in packed)

    def forget_all_but(self, track_ids: Collection[str]) -> None:
        """Remove the lines of files that are gone."""
        kept = {self._path(track_id).name for track_id in track_ids}
        with suppress(OSError):
            for path in list(self._folder.iterdir()):
                if path.name not in kept:
                    path.unlink(missing_ok=True)

    def _path(self, track_id: str) -> Path:
        return self._folder / f"{track_id}.v{_VERSION}.npz"


def _recording(line: Line, said: Sequence[Any]) -> Recording:
    sport, detail, climb, totals = said
    return Recording(line, sport, detail, climb, Totals(*totals))


def _rows_of(line: Line) -> np.ndarray:
    """Whole numbers, each the step from the one before: that packs to a tenth of the floats."""
    rows = []
    for name, unit in _UNITS.items():
        values = getattr(line, name)
        known = np.isfinite(values)
        rows.append(np.where(known, np.rint(np.where(known, values, 0) * unit), _UNKNOWN))
    # WHY twice int64: a step from or to "unknown" wraps around, and wraps back when summed.
    return np.diff(np.array(rows).astype(np.int64), axis=1, prepend=0)


def _line_from(rows: np.ndarray) -> Line:
    whole = np.cumsum(rows, axis=1, dtype=np.int64)
    if whole.shape[0] != len(_UNITS):
        raise ValueError
    values = [
        np.where(row == _UNKNOWN, np.nan, row / unit)
        for row, unit in zip(whole, _UNITS.values(), strict=True)
    ]
    return Line(*values)
