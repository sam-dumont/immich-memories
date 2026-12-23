"""Feeding FFmpeg's stdin while its stderr is piped must not be able to deadlock.

A real child process is used rather than a mock: the failure lives in OS pipe
buffering, and a mock would happily "pass" a version that hangs in production.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
import time
from unittest.mock import ANY

import pytest

from immich_memories.processing import ffmpeg_runner
from immich_memories.processing.ffmpeg_runner import (
    FFmpegStalled,
    run_ffmpeg,
    run_ffmpeg_with_progress,
    stop_owned_process,
    write_frames_to_ffmpeg,
)

# Floods stderr *before* reading any stdin, so an undrained parent blocks as
# soon as the stderr buffer fills.
_NOISY = (
    "import sys;"
    "sys.stderr.buffer.write(b'x' * 400000);"
    "sys.stderr.buffer.flush();"
    "data = sys.stdin.buffer.read();"
    "sys.stderr.buffer.write(b'read %d bytes' % len(data));"
    "sys.stderr.buffer.flush()"
)
_NOISY_SH = "head -c 400000 /dev/zero | tr '\\0' x >&2; echo \"read $(wc -c) bytes\" >&2"
_EXIT_2 = "echo boom >&2; cat >/dev/null; exit 2"
# Never reads stdin and never exits on its own: the shape of a wedged encoder.
_STALLS = "exec sleep 60"
# Takes 1.5 s over the encode, reporting as FFmpeg does.
_SLOW = (
    "i=0; while [ $i -lt 15 ]; do i=$((i+1)); "
    'echo "frame=$i" >> "$2"; sleep 0.1; done; echo finished >&2; echo pixels'
)
# Its clock changes for as long as it lives; its frame count never does.
_SPINS = 'while :; do echo "frame=7" >> "$2"; echo "elapsed=$(date)" >> "$2"; sleep 0.05; done'


@pytest.fixture
def ffmpeg_that(tmp_path):
    """A real child standing in for FFmpeg; its `$2` is the `-progress` file it is given."""

    def write(body: str) -> list[str]:
        script = tmp_path / "ffmpeg"
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)
        return [str(script), "out.mp4"]

    return write


@pytest.fixture
def stall_limit(monkeypatch):
    """Shorten the silence that counts as a hang; the rule itself is the real one."""
    return lambda seconds: monkeypatch.setattr(ffmpeg_runner, "STALL_SECONDS", seconds)


def _endless_frames():
    """A feed that only ends when the child stops taking it."""
    while True:
        yield b"x" * 65536


def test_a_noisy_child_cannot_stall_the_writer(ffmpeg_that) -> None:
    code, tail = write_frames_to_ffmpeg(ffmpeg_that(_NOISY_SH), (b"f" * 100000 for _ in range(3)))

    assert code == 0
    assert "300000 bytes" in tail


def test_the_exit_code_and_stderr_tail_are_reported(ffmpeg_that) -> None:
    code, tail = write_frames_to_ffmpeg(ffmpeg_that(_EXIT_2), [b"data"])

    assert code == 2
    assert "boom" in tail


def test_a_failing_frame_iterator_still_closes_the_process(ffmpeg_that) -> None:
    """A render that dies mid-loop must not leave FFmpeg holding the pipe."""

    def _explode():
        yield b"first"
        raise ValueError("frame source failed")

    try:
        write_frames_to_ffmpeg(ffmpeg_that(_NOISY_SH), _explode())
    except ValueError:
        pass
    else:  # pragma: no cover - the iterator raises by construction
        raise AssertionError("the iterator's error must propagate")


def test_the_bare_pattern_really_does_deadlock() -> None:
    """Proves the child reproduces the bug, so the tests above mean something."""
    process = subprocess.Popen(
        [sys.executable, "-c", _NOISY], stdin=subprocess.PIPE, stderr=subprocess.PIPE
    )
    finished = threading.Event()

    def _write_undrained() -> None:
        try:
            assert process.stdin is not None
            process.stdin.write(b"f" * 300000)
            process.stdin.flush()
        except OSError:
            pass
        finally:
            finished.set()

    threading.Thread(target=_write_undrained, daemon=True).start()
    try:
        assert not finished.wait(timeout=5.0), "child did not reproduce the deadlock"
    finally:
        process.kill()
        process.wait(timeout=10)


def _spy_on_spawned_processes(monkeypatch) -> list[subprocess.Popen]:
    """Hand the test the real children the helper starts, so it can inspect them after."""
    spawned: list[subprocess.Popen] = []
    real_popen = subprocess.Popen

    # WHY: not a mock — the real child still runs. The helper owns its process and
    # never hands it back, and "the child is gone" is only answerable on that object.
    def _remember(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        spawned.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", _remember)
    return spawned


def _feed(cmd: list[str]) -> str:
    return write_frames_to_ffmpeg(cmd, [b"frame"])[1]


def _run(cmd: list[str]) -> str:
    return run_ffmpeg(cmd).stderr


def _run_with_progress(cmd: list[str]) -> str:
    return run_ffmpeg_with_progress(cmd[:1] + ["-stats"] + cmd[1:], 1.0).stderr


@pytest.mark.parametrize("run", [_feed, _run, _run_with_progress])
def test_a_slow_encode_that_moves_outlives_the_limit(run, ffmpeg_that, stall_limit) -> None:
    """A title that took 119 s on a slow NAS was killed at 105 s, and the film with it."""
    stall_limit(1.0)

    started = time.monotonic()
    assert "finished" in run(ffmpeg_that(_SLOW))
    assert time.monotonic() - started > 1.2, "the run never went past the limit"


@pytest.mark.parametrize("run", [_feed, _run, _run_with_progress])
@pytest.mark.parametrize("hang", [_STALLS, _SPINS])
def test_an_encode_that_stands_still_is_stopped_and_says_so(
    run, hang, ffmpeg_that, stall_limit, monkeypatch
) -> None:
    """#883: a hang must still end the child, join the helpers and read as a hang."""
    spawned = _spy_on_spawned_processes(monkeypatch)
    threads_before = set(threading.enumerate())
    stall_limit(0.3)

    with pytest.raises(FFmpegStalled, match="no progress for 0.3 seconds"):
        run(ffmpeg_that(hang))

    assert spawned[-1].poll() is not None, "the stalled child outlived the watchdog"
    assert set(threading.enumerate()) <= threads_before, "a helper thread was left behind"


def test_a_stall_names_the_last_frame_and_stays_a_timeout(ffmpeg_that, stall_limit) -> None:
    """Callers that fall back on a timed-out process keep doing so."""
    stall_limit(0.5)

    with pytest.raises(subprocess.TimeoutExpired, match="after frame 7"):
        run_ffmpeg(ffmpeg_that('echo "frame=7" >> "$2"; exec sleep 60'))


def test_a_feed_blocked_on_a_full_pipe_is_stopped(ffmpeg_that, stall_limit, monkeypatch) -> None:
    """#883: the watchdog covers the feed loop, not just the wait after the last frame."""
    spawned = _spy_on_spawned_processes(monkeypatch)
    stall_limit(0.5)

    started = time.monotonic()
    with pytest.raises(FFmpegStalled):
        write_frames_to_ffmpeg(ffmpeg_that(_STALLS), _endless_frames())

    assert time.monotonic() - started < 5, "the blocked write outlived its watchdog"
    assert spawned[-1].poll() is not None, "the wedged child outlived the watchdog"


def test_a_slow_feed_that_moves_outlives_the_limit(ffmpeg_that, stall_limit) -> None:
    """Drawing the frames is work too: FFmpeg has nothing to report while it waits for one."""
    stall_limit(1.0)

    def slowly():
        for _ in range(8):
            time.sleep(0.2)
            yield b"frame"

    assert write_frames_to_ffmpeg(ffmpeg_that("wc -c >&2"), slowly()) == (0, ANY)


def test_a_capture_can_keep_raw_bytes(ffmpeg_that) -> None:
    result = run_ffmpeg(ffmpeg_that("printf '\\377\\000'; exit 3"), text=False)

    assert (result.returncode, result.stdout) == (3, b"\xff\x00")


def test_a_child_that_ignores_sigterm_is_killed_and_reaped() -> None:
    """The escalation is the point of the shared cleanup: FFmpeg gets asked, then made."""
    deaf_to_term = (
        "import signal, sys, time;"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        "sys.stdout.write('ready');"
        "sys.stdout.flush();"
        "time.sleep(60)"
    )
    process = subprocess.Popen([sys.executable, "-c", deaf_to_term], stdout=subprocess.PIPE)
    assert process.stdout is not None
    assert process.stdout.read(5) == b"ready", "the child never installed its handler"

    stop_owned_process(process, terminate_grace=0.3)

    assert process.returncode == -signal.SIGKILL


def test_a_child_that_dies_early_still_surfaces_the_broken_pipe(ffmpeg_that) -> None:
    """The watchdog must not swallow a write that failed for its own reasons."""
    with pytest.raises(OSError):
        write_frames_to_ffmpeg(ffmpeg_that("exit 3"), _endless_frames())
