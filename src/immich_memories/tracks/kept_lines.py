"""The exact lines of a file, packed to be kept in the store and unpacked for a film."""

from __future__ import annotations

import io
import json
import zipfile
import zlib
from collections.abc import Iterable, Sequence
from dataclasses import astuple
from typing import Any

import numpy as np

from immich_memories.tracks.line import Line
from immich_memories.tracks.reading import Recording, Totals

# Milliseconds, a centimetre of ground, a centimetre of height. No device measures finer.
_UNITS = {"times": 1e3, "latitudes": 1e7, "longitudes": 1e7, "altitudes": 1e2}
_UNKNOWN = np.iinfo(np.int64).min


def packed(recordings: Iterable[Recording]) -> bytes:
    """The recordings of a file as one compressed archive."""
    rows, said = [], []
    for r in recordings:
        rows.append(_rows_of(r.line))
        said.append((r.sport, r.detail, r.climb, astuple(r.totals)))
    lines = {f"line{n}": each for n, each in enumerate(rows)}
    content = io.BytesIO()
    np.savez_compressed(content, allow_pickle=False, names=np.array(json.dumps(said)), **lines)
    return content.getvalue()


def unpacked(content: bytes) -> tuple[Recording, ...] | None:
    """The recordings again, or None when the archive is damaged."""
    try:
        with np.load(io.BytesIO(content), allow_pickle=False) as kept:
            names = json.loads(str(kept["names"]))
            return tuple(
                _recording(_line_from(kept[f"line{n}"]), said) for n, said in enumerate(names)
            )
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile, zlib.error):
        return None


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
