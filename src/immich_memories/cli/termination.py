"""Turn a stop signal into KeyboardInterrupt, so a stopped command unwinds instead of vanishing."""

from __future__ import annotations

import signal
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def stop_on_signals() -> Iterator[None]:
    """Within the block SIGINT and SIGTERM raise KeyboardInterrupt, however the app was started.

    The web client cancels a render by signalling its process group; left to the default the
    process dies with its run row `running` and its scratch folders on disk.

    SIGINT is named too, because Python's own handler misses two cases where only FFmpeg hears
    it and the film goes on without what FFmpeg was making: a script's background job starts
    with SIGINT ignored (and a container's first process with SIGTERM), and `asyncio.run`
    replaces the default handler, and only that one, with a cancel that a failing step outruns.
    """

    def interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    previous = {stop: signal.signal(stop, interrupt) for stop in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield
    finally:
        for stop, handler in previous.items():
            signal.signal(stop, handler)
