"""Bring the store up to date with the track folders: look at all of them, read what is new.

The look compares names, sizes and times with what the store knows, so a folder without changes
costs no read. A new or changed file is read once it looked the same twice, a few seconds apart:
one that is still being copied is left for the next scan. Each file is written down as soon as it
is read, so a scan that is stopped goes on where it was.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from immich_memories.tracks.files import FolderState, spans_of
from immich_memories.tracks.index import Look, Read, TrackIndex, Waiting
from immich_memories.tracks.kept_lines import packed
from immich_memories.tracks.looking import NoAnswer, answer_of, content_of, look_at
from immich_memories.tracks.reading import TrackProblem, TrackUnreadable, read_track

logger = logging.getLogger(__name__)

# In all folders together. A guard against a setting that names the wrong place, no more.
MAX_TRACK_FILES = 100_000
# How long a file must keep its size and time before it is read.
SETTLE_S = 5.0
# How many files were read, and how many there are to read.
OnRead = Callable[[int, int], None]


@dataclass(frozen=True)
class Scan:
    """One scan of some folders, the app's own first; `until` is on the monotonic clock."""

    index: TrackIndex
    folders: Sequence[Path]
    until: float | None = None
    on_read: OnRead = lambda *_: None

    def run(self, *, reads: bool = True) -> None:
        """Look at every folder, then read what waits, as far as the time goes."""
        silent = self._look_at_all()
        if reads:
            self._read_all(silent)
        self.index.tidy([str(folder) for folder in self.folders])

    def _look_at_all(self) -> set[str]:
        """Look at each folder; the ones that don't answer."""
        room = MAX_TRACK_FILES
        silent = set()
        for number, folder in enumerate(self.folders):
            key = str(folder)
            before = self.index.known(key)
            try:
                look = answer_of(folder, partial(look_at, folder, room=room), self.until)
            except NoAnswer as none:
                silent.add(key)
                if none.silent:
                    self.index.saw(key, Look(FolderState.SILENT), before, time.time())
                continue
            # The app's own folder is where the store's folder is. Any other can be a share that
            # isn't mounted now, and that looks like a folder somebody emptied.
            if number and before and look.state is FolderState.OPEN and not look.files:
                look = replace(look, state=FolderState.EMPTY)
            room -= len(look.files)
            if look.ignored:
                logger.warning(
                    "%d track files are not read: the app reads %d at most",
                    look.ignored,
                    MAX_TRACK_FILES,
                )
            self.index.saw(key, look, before, time.time())
        return silent

    def _read_all(self, silent: set[str]) -> None:
        waiting = self.index.to_read([str(f) for f in self.folders if str(f) not in silent])
        for number, file in enumerate(waiting, start=1):
            if file.folder in silent:
                continue
            # Never longer than that, also when the clock was set back since the file was noticed.
            wait = min(SETTLE_S, max(0.0, file.noticed_at + SETTLE_S - time.time()))
            if self.until is not None and time.monotonic() + wait >= self.until:
                return
            time.sleep(wait)
            try:
                self._read_one(file)
            except NoAnswer:
                silent.add(file.folder)
                continue
            self.on_read(number, len(waiting))

    def _read_one(self, file: Waiting) -> None:
        folder = Path(file.folder)
        try:
            before, payload, after = answer_of(
                folder, partial(content_of, folder / file.name), self.until
            )
        except FileNotFoundError:
            self.index.forget(file.folder, [file.name])
            return
        except OSError:
            self.index.keep(file, None)
            return
        as_noticed = (file.size, file.modified_ns)
        if {(s.size, s.modified_ns) for s in (before, after)} != {as_noticed}:
            # It is still being written: the next look sees what became of it.
            return
        self.index.keep(file, self._what_is_in(payload))

    def _what_is_in(self, payload: bytes) -> Read:
        digest = hashlib.sha256(payload).hexdigest()
        return Read(digest) if self.index.has_read(digest) else read_of(payload, digest)


def read_of(payload: bytes, digest: str) -> Read:
    """Everything the store keeps of a file, or why it gives no route."""
    try:
        kind, recordings = read_track(payload)
    except TrackUnreadable as refused:
        if refused.problem is TrackProblem.NO_ACCESS:
            raise
        return Read(digest, problem=refused.problem)
    return Read(digest, kind=kind, spans=spans_of(recordings), lines=packed(recordings))
