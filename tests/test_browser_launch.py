"""One segfault while the browser starts is retried; everything else still fails.

The crash text is what Playwright raises when Chromium dies as it launches.
"""

from __future__ import annotations

import warnings

import pytest

from tests.e2e.browser_launch import relaunching_after_one_segfault

SEGFAULT = (
    "BrowserType.launch: Target page, context or browser has been closed\nBrowser logs:\n"
    "  - [pid=1][err] Received signal 11 SI_KERNEL000000000000\n"
    "  - [pid=1] <process did exit: exitCode=null, signal=SIGSEGV>\n"
)
MISSING_LIBRARY = (
    "BrowserType.launch: Target page, context or browser has been closed\nBrowser logs:\n"
    "  - [pid=1][err] error while loading shared libraries: libnss3.so\n"
    "  - [pid=1] <process did exit: exitCode=127, signal=null>\n"
)


def _launches(*outcomes: str):
    """A launch that raises each non-empty outcome in turn, and the options it was given."""
    left = list(outcomes)
    asked: list[dict] = []

    def launch(**options):
        asked.append(options)
        if failure := left.pop(0):
            raise RuntimeError(failure)
        return "browser"

    return launch, asked


def test_a_browser_that_segfaults_once_is_started_again_and_the_log_says_so() -> None:
    launch, asked = _launches(SEGFAULT, "")

    with pytest.warns(UserWarning, match="segfaulted while starting"):
        browser = relaunching_after_one_segfault(launch)(headless=True)

    assert browser == "browser"
    assert asked == [{"headless": True}, {"headless": True}]


def test_a_second_segfault_in_a_row_fails() -> None:
    launch, asked = _launches(SEGFAULT, SEGFAULT, "")

    with pytest.warns(UserWarning), pytest.raises(RuntimeError, match="SIGSEGV"):
        relaunching_after_one_segfault(launch)()

    assert len(asked) == 2


def test_a_second_segfault_later_in_the_session_fails() -> None:
    launch, asked = _launches(SEGFAULT, "", SEGFAULT, "")
    start = relaunching_after_one_segfault(launch)

    with pytest.warns(UserWarning):
        start()
    with pytest.raises(RuntimeError, match="SIGSEGV"):
        start()

    assert len(asked) == 3


def test_a_browser_that_fails_for_another_reason_is_not_started_again() -> None:
    launch, asked = _launches(MISSING_LIBRARY, "")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(RuntimeError, match="libnss3"):
            relaunching_after_one_segfault(launch)()

    assert len(asked) == 1
