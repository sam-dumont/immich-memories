"""Look at a folder of track files, and read one, without ever waiting for a share that hangs.

A read from a network share that went away can block for good, and nothing can interrupt it. So
each runs in a thread of its own that the caller stops waiting for: after a silence, or at the
caller's own deadline.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from immich_memories.tracks.files import FolderState, is_track_name
from immich_memories.tracks.index import Look, Seen
from immich_memories.tracks.reading import MAX_TRACK_BYTES

T = TypeVar("T")
# A share this long without a word is not going to answer.
SILENCE_S = 30.0
_CHUNK_BYTES = 256 * 1024


class NoAnswer(Exception):
    """The folder didn't answer in time; `silent` when it stopped answering at all."""

    def __init__(self, *, silent: bool) -> None:
        super().__init__()
        self.silent = silent


@dataclass
class _Work:
    """Something under way in a folder, and when it last got anywhere."""

    done: threading.Event = field(default_factory=threading.Event)
    moved: float = field(default_factory=time.monotonic)

    def beat(self) -> None:
        self.moved = time.monotonic()


# What nobody waits for any more, by folder: until it ends, the folder is not asked again.
_LEFT_BEHIND: dict[str, _Work] = {}


def answer_of(folder: Path, ask: Callable[[Callable[[], None]], T], until: float | None) -> T:
    """What `ask` gives. It gets a function to call whenever it moved on.

    NoAnswer at `until` (on the monotonic clock) or after a silence, whichever is first.
    """
    key = str(folder)
    if (left := _LEFT_BEHIND.get(key)) is not None:
        if not left.done.is_set():
            raise NoAnswer(silent=time.monotonic() - left.moved > SILENCE_S)
        del _LEFT_BEHIND[key]
    work = _Work()
    given: list[T] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            given.append(ask(work.beat))
        except BaseException as error:  # noqa: BLE001 - raised again where it is waited for
            failed.append(error)
        finally:
            work.done.set()

    threading.Thread(target=run, name="track-folder", daemon=True).start()
    while not work.done.is_set():
        now = time.monotonic()
        ends = work.moved + SILENCE_S
        if now >= (ends if until is None else min(ends, until)):
            _LEFT_BEHIND[key] = work
            raise NoAnswer(silent=now >= ends)
        work.done.wait((ends if until is None else min(ends, until)) - now)
    if failed:
        raise failed[0]
    return given[0]


def look_at(folder: Path, beat: Callable[[], None], room: int) -> Look:
    """The track files in a folder and those inside it, at most `room` of them.

    Only names, sizes and times are looked at. The folder itself may be a link; links in it are
    left alone, and so is everything hidden.
    """
    found: dict[str, Seen] = {}
    closed: list[str] = []
    inner = [""]
    while inner:
        at = inner.pop()
        try:
            _look_in(folder, at, beat, inner, found)
        except (FileNotFoundError, NotADirectoryError):
            # One inside was deleted a moment ago.
            if not at:
                return Look(FolderState.MISSING)
        # A share that dropped out half-way is an OSError as well: what it held is not deleted.
        except OSError as error:
            if not at:
                refused = isinstance(error, PermissionError)
                return Look(FolderState.CLOSED if refused else FolderState.MISSING)
            closed.append(at)
    state = FolderState.PARTLY if closed else FolderState.OPEN
    kept = {name: found[name] for name in sorted(found)[:room]}
    return Look(state, kept, tuple(closed), ignored=len(found) - len(kept))


def _look_in(
    folder: Path, at: str, beat: Callable[[], None], inner: list[str], found: dict[str, Seen]
) -> None:
    beat()
    with os.scandir(folder / at) as entries:
        for entry in entries:
            beat()
            _sort_in(entry, f"{at}/{entry.name}" if at else entry.name, inner, found)


def _sort_in(entry: os.DirEntry[str], name: str, inner: list[str], found: dict[str, Seen]) -> None:
    if entry.name.startswith("."):
        return
    if entry.is_dir(follow_symlinks=False):
        inner.append(name)
    elif is_track_name(entry.name) and entry.is_file(follow_symlinks=False):
        try:
            about = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            return
        found[name] = Seen(about.st_size, about.st_mtime_ns)


def content_of(path: Path, beat: Callable[[], None]) -> tuple[Seen, bytes, Seen]:
    """A file's content between two looks at it: the same look twice means it held still."""
    before = _seen(path)
    payload = bytearray()
    with path.open("rb") as handle:
        while len(payload) <= MAX_TRACK_BYTES and (chunk := handle.read(_CHUNK_BYTES)):
            payload += chunk
            beat()
    return before, bytes(payload[: MAX_TRACK_BYTES + 1]), _seen(path)


def _seen(path: Path) -> Seen:
    about = path.stat(follow_symlinks=False)
    return Seen(about.st_size, about.st_mtime_ns)
