"""FFmpeg progress parsing and process runner."""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Generator, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from typing import IO, Any

from immich_memories.processing.remote_render_budget import STALL_SECONDS, StallGuard
from immich_memories.processing.render_control import owned_child
from immich_memories.progress_text import Stage, coded

logger = logging.getLogger(__name__)

__all__ = [
    "FFmpegProgress",
    "FFmpegStalled",
    "AssemblyContext",
    "_parse_ffmpeg_time",
    "_parse_ffmpeg_progress",
    "read_progress_values",
    "run_ffmpeg",
    "run_ffmpeg_with_progress",
    "drain_stderr_tail",
    "ffmpeg_error_excerpt",
    "ffmpeg_exit_reason",
    "ffmpeg_major_version",
    "audio_file_source",
    "filter_complex_from_file",
    "filter_path",
    "stop_owned_process",
    "write_frames_to_ffmpeg",
]

FFMPEG_STDERR_TAIL_BYTES = 64 * 1024

# How long a thread this module started gets to end once its work is over: a
# reader noticing EOF, a cancelled watchdog waking up.
_THREAD_JOIN_SECONDS = 10.0

# What a child that means to stop on SIGTERM is given: FFmpeg finishes the file
# it is writing, then exits. The second grace is the kernel's, for delivering
# SIGKILL and letting us reap what is left.
TERMINATE_GRACE_SECONDS = 5.0
KILL_GRACE_SECONDS = 5.0

# How often the watchdog compares FFmpeg's progress with what it last saw.
_WATCH_INTERVAL_SECONDS = 1.0
_PROGRESS_TAIL_BYTES = 4096
# What moves only when FFmpeg does work. Its progress block also carries a clock and a
# rate, which change while it is stuck.
_WORK_KEYS = ("frame", "out_time_us", "total_size")

# What FFmpeg rewrites in place while it runs; never the reason it stopped.
_PROGRESS_PREFIXES = ("size=", "frame=", "time=")


def ffmpeg_error_excerpt(stderr: str, *, max_lines: int = 6) -> str:
    """The lines of an FFmpeg stderr that say why it failed.

    FFmpeg redraws its progress line with carriage returns, so after a few
    minutes the tail of stderr is nothing but ``size=... time=...`` and the
    error it printed earlier is outside any ``stderr[-500:]`` window. A user
    reported "Audio mixing failed" followed by seven progress lines and not
    one word about the cause (#779). Deprecation notices are dropped too: they
    are printed on success as well.
    """
    lines = (line.strip() for line in stderr.replace("\r", "\n").split("\n"))
    kept = [
        line
        for line in lines
        if line and not line.startswith(_PROGRESS_PREFIXES) and "deprecated" not in line
    ]
    if not kept:
        return stderr.strip()[-500:]
    return "\n".join(kept[-max_lines:])


def ffmpeg_exit_reason(returncode: int) -> str:
    """Say how FFmpeg ended: its own exit code, or the signal that killed it.

    A killed FFmpeg prints nothing on its way out, so its stderr ends on the
    progress ticker and reads exactly like a stall that stopped for no reason.
    #782 spent a whole report on that ambiguity. Python reports a signal as a
    negative returncode, and SIGKILL on a container is almost always the memory
    cap rather than anything FFmpeg decided to do.
    """
    if returncode >= 0:
        return f"exit {returncode}"
    try:
        name = signal.Signals(-returncode).name
    except ValueError:
        return f"killed by signal {-returncode}"
    if name == "SIGKILL":
        return f"killed by {name}, usually the container memory limit"
    return f"killed by {name}"


def _parse_ffmpeg_major(banner: str) -> int:
    """Major version from an ``ffmpeg -version`` banner; 0 when unreadable.

    Distro builds print ``ffmpeg version 6.1.1-3ubuntu5``, static builds
    ``n7.1``, git snapshots ``N-118000-g...``. A snapshot is newer than any
    release, so it counts as current.
    """
    match = re.match(r"ffmpeg version (N-|n?(\d+))", banner)
    if match is None:
        return 0
    return 99 if match.group(1) == "N-" else int(match.group(2))


@functools.cache
def ffmpeg_major_version() -> int:
    """Major version of the ffmpeg on PATH, read once; 0 when it cannot be run."""
    try:
        result = subprocess.run(  # noqa: S603, S607
            ["ffmpeg", "-version"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    return _parse_ffmpeg_major(result.stdout)


def filter_complex_from_file(graph_path: Path) -> list[str]:
    """The ``-filter_complex`` arguments that read the graph from a file.

    FFmpeg 7 introduced ``-/filter_complex`` and deprecated
    ``-filter_complex_script``; FFmpeg 9 removed the old spelling, and
    FFmpeg 6 and older never had the new one. Both are still in the wild:
    Ubuntu 24.04 ships 6.1, Homebrew ships 9.
    """
    if ffmpeg_major_version() >= 7:
        return ["-/filter_complex", str(graph_path)]
    return ["-filter_complex_script", str(graph_path)]


def filter_path(path: object) -> str:
    """A file path as a filter option value inside a filter graph.

    WHY (#2348): FFmpeg unescapes the graph first, then the filter's options, so
    one level of quoting is spent before the option parser sees the value. A ':'
    (a Windows drive) or an apostrophe (a home folder) then broke every caption.
    Escape once for the options, then once more for the graph.
    """
    option = "".join("\\" + c if c in "\\':" else c for c in str(path))
    return "".join("\\" + c if c in "\\'[],;" else c for c in option)


def audio_file_source(path: object) -> str:
    """A filter graph source that reads an audio file's default audio stream.

    WHY (#3114): FFmpeg 7's command line reads every `-i` file on its own
    thread and pushes it into the graph as fast as it decodes, where FFmpeg 6
    read an input only when the graph asked. `acrossfade` ends its output as
    soon as its second input reaches end of file, drained first input or not,
    so on the image's FFmpeg 7.1 a 10 s clip then a 1 s clip came out under
    2 s long in 50 runs of 50. Music fed to sidechaincompress the same way
    stopped partway in 11 mixes of 20. A source inside the graph reads only
    when its filter asks for audio: 50 of 50 and 20 of 20 came out whole.
    """
    return f"amovie={filter_path(path)}"


def drain_stderr_tail(
    stream: IO[bytes],
    tail: bytearray,
    *,
    limit: int = FFMPEG_STDERR_TAIL_BYTES,
) -> None:
    """Read a pipe to EOF, keeping only its newest bytes.

    Run this on a thread for any FFmpeg process whose stdin is fed frame by
    frame: FFmpeg writes stats/warnings to stderr from its transcode loop and
    stops reading stdin once the 64 KB OS pipe is full, which deadlocks the
    frame writer. Draining continuously keeps the pipe empty and still leaves
    the error tail available for diagnostics.
    """
    while chunk := stream.read(65536):
        tail.extend(chunk)
        if len(tail) > limit:
            del tail[:-limit]


def stop_owned_process(
    process: subprocess.Popen[Any],
    *,
    terminate_grace: float | None = None,
    kill_grace: float | None = None,
) -> None:
    """End a child we own and reap it: terminate, bounded wait, kill, reap.

    Every owned FFmpeg gets the same ending, and the half that keeps getting
    forgotten is the reap: a ``wait(timeout=...)`` that raises leaves the child
    running, unreaped and holding its pipes (#883). SIGTERM first, so FFmpeg can
    close the file it was writing; SIGKILL only for one that ignores it.
    """
    if process.poll() is not None:
        return
    terminate_grace = TERMINATE_GRACE_SECONDS if terminate_grace is None else terminate_grace
    kill_grace = KILL_GRACE_SECONDS if kill_grace is None else kill_grace
    with contextlib.suppress(OSError):
        process.terminate()
    try:
        process.wait(timeout=terminate_grace)
        return
    except subprocess.TimeoutExpired:
        pass
    with contextlib.suppress(OSError):
        process.kill()
    try:
        process.wait(timeout=kill_grace)
    except subprocess.TimeoutExpired:
        logger.error("Child pid %s survived SIGKILL; it stays unreaped", process.pid)


def _feed_frames(stdin: IO[bytes], frames: Iterable[bytes | bytearray | memoryview]) -> None:
    """Write every frame, and close stdin whatever happened.

    FFmpeg only finishes its output file once stdin reaches EOF, so a frame
    source that raises still owes the child its close.
    """
    try:
        for frame in frames:
            stdin.write(frame)
    finally:
        with contextlib.suppress(OSError):
            stdin.close()


class FFmpegStalled(subprocess.TimeoutExpired):
    """FFmpeg stopped moving and was ended; a slow run that still moves never raises this."""

    def __init__(self, cmd: list[str], seconds: float, last_frame: str | None):
        super().__init__(cmd, seconds)
        self.last_frame = last_frame

    def __str__(self) -> str:
        reached = f" after frame {self.last_frame}" if self.last_frame else ""
        return f"FFmpeg made no progress for {self.timeout:g} seconds{reached} and was stopped"


def read_progress_values(progress_file: Path) -> dict[str, str]:
    """Return the latest value of each key ffmpeg wrote to its progress file."""
    try:
        with progress_file.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - _PROGRESS_TAIL_BYTES))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return {}
    lines = text.splitlines()
    if size > _PROGRESS_TAIL_BYTES:
        lines = lines[1:]
    values: dict[str, str] = {}
    for line in lines:
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    return values


class _Watch:
    """What a watched FFmpeg run last reported, and whether it was ended for standing still."""

    def __init__(self, cmd: list[str], progress_file: Path):
        self.cmd = [cmd[0], "-progress", str(progress_file), *cmd[1:]]
        self.frames_fed = 0
        self._progress_file = progress_file
        self._seconds = STALL_SECONDS
        self._stalled = Event()
        self._last_frame: str | None = None

    def _work_done(self) -> tuple[object, ...]:
        values = read_progress_values(self._progress_file)
        self._last_frame = values.get("frame")
        return (self.frames_fed, *(values.get(key) for key in _WORK_KEYS))

    def _run(self, process: subprocess.Popen[Any], done: Event) -> None:
        guard = StallGuard(time.monotonic(), self._seconds)
        while not done.wait(min(_WATCH_INTERVAL_SECONDS, self._seconds / 4)):
            if process.poll() is not None:
                return
            if guard.stalled(running=True, progress=self._work_done(), now=time.monotonic()):
                self._stalled.set()
                with contextlib.suppress(OSError):
                    process.kill()
                return

    @contextlib.contextmanager
    def over(self, process: subprocess.Popen[Any]) -> Iterator[None]:
        """Own ``process`` for the block: end it if it stalls, and always reap it.

        A thread rather than a check between frames: a write blocked on a full pipe
        cannot look at a clock, and only the child's end of that pipe going away wakes it.
        """
        done = Event()
        watchdog = Thread(target=self._run, args=(process, done), name="ffmpeg-stall", daemon=True)
        watchdog.start()
        try:
            with owned_child(process):
                yield
        except OSError:
            # Writing to the child the watchdog just killed fails with EPIPE. The
            # stall is the honest story, and it is told below.
            if not self._stalled.is_set():
                raise
        finally:
            done.set()
            watchdog.join(timeout=_THREAD_JOIN_SECONDS)
            stop_owned_process(process)
        if self._stalled.is_set():
            raise FFmpegStalled(self.cmd, self._seconds, self._last_frame)


@contextlib.contextmanager
def _watched(cmd: list[str]) -> Iterator[_Watch]:
    """A watch for one run of ``cmd``, with the scratch file its progress goes to."""
    with tempfile.TemporaryDirectory(prefix="immich-memories-ffmpeg-") as scratch:
        yield _Watch(cmd, Path(scratch) / "progress")


def run_ffmpeg(cmd: list[str], *, text: bool = True) -> subprocess.CompletedProcess[Any]:
    """Run FFmpeg to its end, however slow, and capture its output.

    The render's replacement for ``subprocess.run(..., timeout=N)``: a limit in seconds
    guesses the machine's speed and lost whole films on slow ones. Only a run whose frame,
    time and size all stand still for `STALL_SECONDS` is ended, with `FFmpegStalled` (a
    ``subprocess.TimeoutExpired``).
    """
    with _watched(cmd) as watch:
        process = subprocess.Popen(  # noqa: S603
            watch.cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        with watch.over(process):
            output = process.communicate()
    stdout, stderr = (part.decode(errors="replace") for part in output) if text else output
    return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)


def write_frames_to_ffmpeg(
    cmd: list[str],
    frames: Iterable[bytes | bytearray | memoryview],
    *,
    stderr_limit: int = FFMPEG_STDERR_TAIL_BYTES,
) -> tuple[int, str]:
    """Feed frames to FFmpeg's stdin while draining its stderr, and report both.

    Every caller that pipes frames in has to do this the same way, and getting
    it wrong hangs the render rather than failing it: FFmpeg writes progress to
    stderr from its transcode loop, stops reading stdin once that 64 KB pipe is
    full, and the writer blocks forever at 0% CPU. Reading stderr after wait()
    is too late by definition.

    A slow feed or a slow encode takes the time it needs. When no frame goes in and
    FFmpeg's own progress stands still for `STALL_SECONDS`, during the feed loop or
    after it (#883), the child is killed and reaped and `FFmpegStalled` is raised.

    Returns the exit code and the tail of stderr. stdin is closed and the reader
    joined even when the frame iterator raises, so a failure part-way through
    cannot leak the process.
    """
    tail = bytearray()
    with _watched(cmd) as watch:

        def counted() -> Iterator[bytes | bytearray | memoryview]:
            for frame in frames:
                yield frame
                watch.frames_fed += 1

        process = subprocess.Popen(watch.cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert process.stdin is not None
        assert process.stderr is not None
        reader = Thread(
            target=drain_stderr_tail,
            args=(process.stderr, tail),
            kwargs={"limit": stderr_limit},
            daemon=True,
        )
        reader.start()
        try:
            with watch.over(process):
                _feed_frames(process.stdin, counted())
                process.wait()
        except BrokenPipeError as exc:
            # The pipe only says the child is gone; what it printed says why.
            reader.join(timeout=_THREAD_JOIN_SECONDS)
            said = ffmpeg_error_excerpt(bytes(tail).decode(errors="replace"))
            raise BrokenPipeError(exc.errno, f"FFmpeg stopped reading frames: {said}") from exc
        finally:
            reader.join(timeout=_THREAD_JOIN_SECONDS)
    return process.returncode, bytes(tail).decode(errors="replace").strip()


def read_frames_from_ffmpeg(cmd: list[str], frame_bytes: int) -> Generator[bytes]:
    """The raw frames FFmpeg writes to its stdout, one at a time.

    Watched like the runs above: one that stands still is ended with `FFmpegStalled`. One that
    fails, or that gives no frame at all, raises RuntimeError with what FFmpeg said.
    """
    tail = bytearray()
    with _watched(cmd) as watch:
        process = subprocess.Popen(  # noqa: S603
            watch.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        assert process.stdout is not None
        assert process.stderr is not None
        reader = Thread(target=drain_stderr_tail, args=(process.stderr, tail), daemon=True)
        reader.start()
        try:
            with watch.over(process):
                while len(frame := process.stdout.read(frame_bytes)) == frame_bytes:
                    yield frame
                    watch.frames_fed += 1
                process.wait()
        finally:
            reader.join(timeout=_THREAD_JOIN_SECONDS)
        if process.returncode or not watch.frames_fed:
            said = ffmpeg_error_excerpt(bytes(tail).decode(errors="replace"))
            reason = ffmpeg_exit_reason(process.returncode)
            raise RuntimeError(f"FFmpeg gave no frames to draw on ({reason}): {said}")


@dataclass
class FFmpegProgress:
    """Progress information from FFmpeg encoding."""

    frame: int = 0
    fps: float = 0.0
    time_seconds: float = 0.0
    speed: float = 0.0
    percent: float = 0.0
    eta_seconds: float | None = None

    def __str__(self) -> str:
        eta_str = f"{self.eta_seconds:.0f}s" if self.eta_seconds else "calculating..."
        return f"{self.percent:.1f}% @ {self.speed:.1f}x speed, ETA: {eta_str}"


@dataclass
class AssemblyContext:
    """Bundle of resolved assembly parameters shared across assembly methods.

    Centralizes resolution, HDR, pixel format, and colorspace decisions
    that are duplicated across all assembly functions.
    """

    target_w: int
    target_h: int
    pix_fmt: str
    hdr_type: str
    clip_hdr_types: list[str | None]
    clip_primaries: list[str | None]
    colorspace_filter: str
    target_fps: int = 30
    fade_duration: float = 0.5
    # The hardware clips may be decoded on; None decodes in software.
    decode_capabilities: Any = None


def _parse_ffmpeg_time(time_str: str) -> float:
    try:
        # Handle negative times
        if time_str.startswith("-"):
            return 0.0
        parts = time_str.split(":")
        if len(parts) == 3:
            hours, mins, secs = parts
            return float(hours) * 3600 + float(mins) * 60 + float(secs)
        elif len(parts) == 2:
            mins, secs = parts
            return float(mins) * 60 + float(secs)
        else:
            return float(time_str)
    except (ValueError, IndexError):
        return 0.0


def _parse_ffmpeg_progress(line: str, total_duration: float) -> FFmpegProgress | None:
    """Parse an FFmpeg progress line and return progress info.

    FFmpeg outputs lines like:
    frame=  123 fps= 45 q=28.0 size=    1234kB time=00:00:05.12 bitrate= 123.4kbits/s speed=1.23x
    """
    progress = FFmpegProgress()

    # Extract frame
    frame_match = re.search(r"frame=\s*(\d+)", line)
    if frame_match:
        progress.frame = int(frame_match.group(1))

    # Extract fps
    fps_match = re.search(r"fps=\s*([\d.]+)", line)
    if fps_match:
        progress.fps = float(fps_match.group(1))

    # Extract time (most important for progress)
    time_match = re.search(r"time=\s*([\d:.N/A-]+)", line)
    if time_match:
        time_str = time_match.group(1)
        if time_str != "N/A":
            progress.time_seconds = _parse_ffmpeg_time(time_str)

    # Extract speed
    speed_match = re.search(r"speed=\s*([\d.]+)x", line)
    if speed_match:
        progress.speed = float(speed_match.group(1))

    # Calculate percentage and ETA
    if total_duration > 0 and progress.time_seconds >= 0:
        progress.percent = min(100.0, (progress.time_seconds / total_duration) * 100)

        if progress.speed > 0:
            remaining_time = total_duration - progress.time_seconds
            progress.eta_seconds = remaining_time / progress.speed

    # Only return if we got meaningful data
    if progress.time_seconds > 0 or progress.frame > 0:
        return progress
    return None


def _find_buffer_split_pos(buffer: str) -> int:
    cr_pos = buffer.find("\r")
    lf_pos = buffer.find("\n")
    if cr_pos == -1:
        return lf_pos
    if lf_pos == -1:
        return cr_pos
    return min(cr_pos, lf_pos)


def _build_progress_status(progress: FFmpegProgress) -> str:
    time_str = f"{int(progress.time_seconds // 60)}:{int(progress.time_seconds % 60):02d}"
    if progress.speed > 0:
        return coded(Stage.RENDER_ENCODING_SPEED, time=time_str, speed=f"{progress.speed:.1f}")
    return coded(Stage.RENDER_ENCODING_TIME, time=time_str)


def _try_report_line(
    line: str,
    total_duration: float,
    progress_callback: Callable[[float, str], None],
    last_progress_time: list[float],
) -> None:
    now = time.time()
    if now - last_progress_time[0] < 0.5:
        return
    progress = _parse_ffmpeg_progress(line, total_duration)
    if not progress:
        return
    last_progress_time[0] = now
    status = _build_progress_status(progress)
    try:
        progress_callback(progress.percent, status)
    except (OSError, RuntimeError):
        logger.debug("Progress callback failed", exc_info=True)


def _process_buffer(
    buffer: str,
    stderr_lines: list[str],
    total_duration: float,
    progress_callback: Callable[[float, str], None] | None,
    last_progress_time: list[float],
) -> str:
    while "\r" in buffer or "\n" in buffer:
        split_pos = _find_buffer_split_pos(buffer)
        line = buffer[:split_pos].strip()
        buffer = buffer[split_pos + 1 :]
        if not line:
            continue
        stderr_lines.append(line)
        if progress_callback:
            _try_report_line(line, total_duration, progress_callback, last_progress_time)
    return buffer


def _drain_stderr_pipe(
    pipe: IO[str],
    stderr_lines: list[str],
    total_duration: float,
    progress_callback: Callable[[float, str], None] | None,
) -> None:
    last_progress_time = [time.time()]  # Mutable container for nonlocal update
    buffer = ""
    while True:
        chunk = pipe.read(4096)
        if not chunk:
            if buffer.strip():
                stderr_lines.append(buffer.strip())
            break
        buffer += chunk
        buffer = _process_buffer(
            buffer, stderr_lines, total_duration, progress_callback, last_progress_time
        )


def _add_streamlit_ctx(thread: Thread) -> None:
    """Attach Streamlit script context so progress callbacks work in Streamlit threads."""
    with contextlib.suppress(ImportError):
        from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx is not None:
            add_script_run_ctx(thread, ctx)


def run_ffmpeg_with_progress(
    cmd: list[str],
    total_duration: float,
    progress_callback: Callable[[float, str], None] | None = None,
) -> subprocess.CompletedProcess:
    """Run FFmpeg command and parse progress output.

    Args:
        cmd: FFmpeg command as list of arguments.
        total_duration: Expected output duration in seconds.
        progress_callback: Callback receiving (percent, status_message).

    Returns:
        CompletedProcess with return code and stderr.
    """
    if "-stats" not in cmd:
        cmd = cmd[:1] + ["-stats"] + cmd[1:]

    stderr_lines: list[str] = []
    with _watched(cmd) as watch:
        process = subprocess.Popen(
            watch.cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            bufsize=1,
        )
        stderr_thread = Thread(
            target=_drain_stderr_pipe,
            args=(process.stderr, stderr_lines, total_duration, progress_callback),
        )
        _add_streamlit_ctx(stderr_thread)
        stderr_thread.start()
        try:
            with watch.over(process):
                process.wait()
        finally:
            stderr_thread.join(timeout=_THREAD_JOIN_SECONDS)

    return subprocess.CompletedProcess(
        args=cmd,
        returncode=process.returncode,
        stdout="",
        stderr="\n".join(stderr_lines),
    )
