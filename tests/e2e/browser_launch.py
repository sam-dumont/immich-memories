"""Start the browser again, once, when it died of a segmentation fault as it started.

Chromium now and then segfaults inside its own start-up, before any page exists (seen on
main, 2026-12-16). The browser belongs to the whole session, so that one crash failed every
browser test left on its worker. A crash Playwright's log doesn't name, a second crash, and a
crash once tests are running all fail as before.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable
from typing import TypeVar

_Browser = TypeVar("_Browser")

# Playwright's own line about the process it started.
_SEGFAULT = "<process did exit: exitCode=null, signal=SIGSEGV>"


def relaunching_after_one_segfault(launch: Callable[..., _Browser]) -> Callable[..., _Browser]:
    """`launch`, tried a second time after the first segfault this session's browser had."""
    crashed = False

    def start(**options: object) -> _Browser:
        nonlocal crashed
        try:
            return launch(**options)
        except Exception as error:
            if crashed or _SEGFAULT not in str(error):
                raise
            crashed = True
            warnings.warn(
                "The browser segfaulted while starting and is started once more", stacklevel=2
            )
        return launch(**options)

    return start
