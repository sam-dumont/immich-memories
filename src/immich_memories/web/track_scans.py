"""Keeps the store up to date with the track folders for as long as the web app runs.

A thread of its own looks at the folders every `tracks.scan_minutes`, soon after the setting
changes, and when the page asks. The daily automation timer can't do it: it waits for a whole
film. Reading files takes a fifth of a second each and would make the pages slow, so whenever
there is something to read a `tracks scan` child process does it, at a low priority.
"""

from __future__ import annotations

import logging
import os
import subprocess  # nosec B404 - starts this install's own CLI
import threading
import time
from collections.abc import Callable
from contextlib import suppress

from immich_memories.config.loader import Config, get_config, loaded_config_file
from immich_memories.config.models.tracks import TracksConfig
from immich_memories.self_command import self_command
from immich_memories.tracks.library import (
    SCAN_RUNNING_EXIT,
    ScanRunning,
    TrackLibrary,
    track_library,
)

logger = logging.getLogger(__name__)

# How soon a changed setting is noticed.
_POLL_S = 5.0
_NICE = 10


class TrackScans:
    """The timed scans of one web app process."""

    def __init__(
        self,
        config: Callable[[], Config] = get_config,
        library: Callable[[], TrackLibrary] = track_library,
    ) -> None:
        self._config = config
        self._library = library
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._asked = threading.Event()
        self._busy = False
        self._child: subprocess.Popen[bytes] | None = None
        # The folders of the last scan, and when it ended.
        self._folders: list[str] | None = None
        self._ended: float | None = None
        self.failed = False

    @property
    def running(self) -> bool:
        """Whether a scan is under way, or asked for and about to start."""
        return self._busy or self._asked.is_set()

    def start(self) -> None:
        """Look at the folders now, unless the timer is off, and from then on by the setting."""
        # Its own event: a thread that is still ending must not be woken for another round.
        self._stopped = threading.Event()
        threading.Thread(
            target=self._run, args=(self._stopped,), name="track-scans", daemon=True
        ).start()

    def stop(self) -> None:
        """End the timer, and a child that is reading: it goes on where it was next time."""
        self._stopped.set()
        self._wake.set()
        if (child := self._child) is not None:
            with suppress(OSError):
                child.terminate()

    def ask(self) -> None:
        """Scan now."""
        self._asked.set()
        self._wake.set()

    def _run(self, stopped: threading.Event) -> None:
        while not stopped.is_set():
            self.tick()
            self._wake.wait(_POLL_S)
            self._wake.clear()

    def tick(self) -> None:
        """Scan if it is time to, if somebody asked, or if the setting names other folders."""
        try:
            setting = self._config().tracks
            asked = self._asked.is_set()
            if not (asked or self._is_due(setting)):
                return
            self._busy = True
            self._asked.clear()
            self._folders = setting.folders
            self._scan(everything=asked)
            self.failed = False
        except ScanRunning:
            # Whoever is scanning reads the same files.
            self.failed = False
        # WHY: the next look may work again. Only the kind of error is told: its message could
        # hold a path.
        except Exception as error:  # noqa: BLE001
            self.failed = True
            logger.warning("The track folders could not be scanned: %s", type(error).__name__)
        finally:
            if self._busy:
                self._busy = False
                self._ended = time.monotonic()

    def _is_due(self, setting: TracksConfig) -> bool:
        if self._folders is None and not setting.scan_minutes:
            self._folders = setting.folders
        if setting.folders != self._folders:
            return True
        ended = self._ended
        return bool(setting.scan_minutes) and (
            ended is None or time.monotonic() - ended >= setting.scan_minutes * 60
        )

    def _scan(self, *, everything: bool) -> None:
        """Look at the folders, and have the new files read.

        A file that couldn't be opened is tried again when `everything` is asked for, or when
        there are others to read.
        """
        library = self._library()
        library.scan(reads=False)
        if library.kept.has_unread(also_closed=everything) and not self._stopped.is_set():
            self._read()

    def _read(self) -> None:
        config = loaded_config_file()
        self._child = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed arguments, no shell
            [*self_command(), *(["--config", str(config)] if config else []), "tracks", "scan"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, self._child.pid, _NICE)
        code = self._child.wait()
        self._child = None
        if code == SCAN_RUNNING_EXIT:
            raise ScanRunning
        if code and not self._stopped.is_set():
            raise ChildFailed


class ChildFailed(Exception):
    """The process that reads the files ended with an error."""


track_scans = TrackScans()
