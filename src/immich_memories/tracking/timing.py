"""Task-local spans, buffered until a run is saved. Worker pools copy this context."""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from itertools import count
from typing import Any

from opentelemetry import trace

from immich_memories.logging_config import SecretRedactionFilter, redact_secrets
from immich_memories.process_start import Startup
from immich_memories.tracking import otel, peak_memory
from immich_memories.tracking.phase_forecast import PhaseForecast

# The lines a run keeps for its report; the report shows the tail, the counts cover all.
LOG_LINES = 5000

_active: ContextVar[Collector | None] = ContextVar("run_timing", default=None)
_parent: ContextVar[Span | None] = ContextVar("timing_parent", default=None)


@dataclass
class Span:
    span_id: int
    name: str
    parent_id: int | None
    start: float
    duration: float = 0.0
    items: int | None = None
    attributes: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: dict[str, Any] | None = None
    # Resident bytes at the span's highest point: this process, and it plus its children.
    peak_rss: int | None = None
    peak_tree_rss: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Portable representation shared by the store, reports and matrix exports."""
        return asdict(self)


@dataclass
class Collector:
    run_id: str | None = None
    now: Callable[[], float] = time.perf_counter
    spans: list[Span] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    forecast: PhaseForecast | None = None
    private_terms: set[str] = field(default_factory=set)
    private_ids: set[str] = field(default_factory=set)
    # The configured Immich servers' host names, which a run's own warnings leave out.
    hosts: set[str] = field(default_factory=set)
    # Warning lines about a try that was made again: no news once the run is over.
    tried_again: set[str] = field(default_factory=set)
    _ids: Any = field(default_factory=lambda: count(1), repr=False)

    def interval(
        self,
        name: str,
        start: float,
        duration: float,
        items: int | None,
        attributes: dict[str, float] | None = None,
    ) -> None:
        """Fold an existing progress clock into the same span buffer, and the trace."""
        otel.interval(name, otel.wall(start), otel.wall(start + duration), {"items": items})
        parent = _parent.get()
        self.spans.append(
            Span(
                next(self._ids),
                name,
                parent.span_id if parent else None,
                start,
                duration,
                items=items,
                attributes=dict(attributes or {}),
            )
        )


class _RunLogHandler(logging.Handler):
    def __init__(self, collector: Collector) -> None:
        super().__init__()
        self.collector = collector
        self.addFilter(SecretRedactionFilter())

    def emit(self, record: logging.LogRecord) -> None:
        if active() is not self.collector:
            return
        message = self.format(record)
        counts = self.collector.diagnostics.setdefault("log_counts", {})
        counts[record.levelname] = counts.get(record.levelname, 0) + 1
        logs = self.collector.logs
        logs.append(message)
        if len(logs) > LOG_LINES:
            del logs[: len(logs) - LOG_LINES]
        current = _parent.get()
        if record.levelno >= logging.WARNING and current is not None:
            current.warnings.append(message)
            if getattr(record, "tried_again", False):
                self.collector.tried_again.add(message)
            if len(current.warnings) <= otel.EVENTS_PER_SPAN:
                # A log line quotes what it is about, a name included: its words are content.
                shown = message if otel.capturing_content() else otel.HIDDEN
                trace.get_current_span().add_event(
                    "warning", {"message": shown, "log.logger": record.name}
                )


def describe_error(error: BaseException) -> dict[str, Any]:
    """An error as runs keep it: type, redacted message, and this package's frames only."""
    return {
        "type": type(error).__name__,
        "message": redact_secrets(str(error)),
        "frames": [
            f"{frame.filename.split('immich_memories/')[-1]}:{frame.lineno}:{frame.name}"
            for frame in traceback.extract_tb(error.__traceback__)
            if "immich_memories/" in frame.filename
        ],
    }


def clean_exit(error: BaseException) -> bool:
    """sys.exit(0) or a bare sys.exit() ends work that finished; it is not a failure."""
    return isinstance(error, SystemExit) and error.code in (0, None)


def clock() -> float:
    """The run's one clock, so intervals folded in line up with the spans around them."""
    collected = active()
    return collected.now() if collected is not None else time.perf_counter()


def expected_fallback_level() -> int:
    """INFO where the running install's tier makes a fallback the documented default, else WARNING.

    A Basic install has no GPU runtime: CPU titles and software encoding are what it is
    sold as, so a probe finding no device is no news. The tier is read from the run in
    progress; outside a run (preflight, a bare title command) the fallback stays a warning.
    """
    collected = active()
    tier = collected.diagnostics.get("tier") if collected is not None else None
    return logging.INFO if tier == "basic" else logging.WARNING


def active() -> Collector | None:
    """Return this task's buffer, or None outside an instrumented run."""
    return _active.get()


@contextmanager
def collecting(*, now: Callable[[], float] = time.perf_counter) -> Iterator[Collector]:
    """Isolate runs while letting copied worker contexts append to the same buffer."""
    collector = Collector(now=now)
    token = _active.set(collector)
    parent_token = _parent.set(None)
    handler = _RunLogHandler(collector)
    logger = logging.getLogger("immich_memories")
    logger.addHandler(handler)
    try:
        yield collector
    finally:
        logger.removeHandler(handler)
        _parent.reset(parent_token)
        _active.reset(token)


def open_at(root: Span, startup: Startup | None) -> None:
    """Move the root span back to process start and name the time before it `startup`.

    Each phase mark closes one `startup.<phase>` child where the previous one ended, and
    `startup.run_record` runs from the last mark to the root's old opening, so the children
    cover the startup span with no gap.
    """
    collector = active()
    if collector is None or startup is None or not startup.started < root.start:
        return
    opened = root.start
    root.start = startup.started
    whole = Span(
        next(collector._ids), "startup", root.span_id, startup.started, opened - startup.started
    )
    collector.spans.append(whole)
    traced = otel.start("startup", at=otel.wall(startup.started))
    token = _parent.set(whole)
    try:
        with otel.current(traced):
            begin = startup.started
            for phase, ended in startup.marks:
                if begin <= ended <= opened:
                    collector.interval(f"startup.{phase}", begin, ended - begin, None)
                    begin = ended
            collector.interval("startup.run_record", begin, opened - begin, None)
    finally:
        _parent.reset(token)
        otel.end(traced, at=otel.wall(opened))


@contextmanager
def span(
    name: str, *, items: int | None = None, traced: bool = True, **attributes: float
) -> Iterator[Span]:
    """Measure one operation, retaining its exception and application frames on failure.

    The measurement is also a trace span, sent when it closes; `traced=False` leaves that to
    a caller holding a span of its own (a run's root, whose outcome is known only later).
    """
    collector = active()
    now = collector.now if collector else time.perf_counter
    parent = _parent.get()
    measured = Span(
        next(collector._ids) if collector else 0,
        name,
        parent.span_id if parent else None,
        now(),
        items=items,
        attributes=attributes,
    )
    sent = otel.start(name, {"items": items} | attributes) if traced else None
    token = _parent.set(measured)
    watch = peak_memory.watch_open() if collector else None
    try:
        with otel.current(sent) if sent is not None else nullcontext():
            yield measured
    except BaseException as error:
        _failed(measured, sent, error)
        raise
    finally:
        measured.duration = max(0.0, now() - measured.start)
        if watch is not None:
            peak_memory.watch_close(watch)
            measured.peak_rss, measured.peak_tree_rss = watch.own, watch.tree
        _parent.reset(token)
        if collector is not None:
            collector.spans.append(measured)
        if sent is not None:
            _end(sent, measured)


def _failed(measured: Span, sent: trace.Span | None, error: BaseException) -> None:
    if clean_exit(error):
        return
    measured.error = describe_error(error)
    if sent is not None:
        otel.record_error(sent, measured.error)


def _end(sent: trace.Span, measured: Span) -> None:
    sent.set_attributes(
        {
            key: value
            for key, value in {
                "process.peak_rss_bytes": measured.peak_rss,
                "process.peak_tree_rss_bytes": measured.peak_tree_rss,
                "warnings": len(measured.warnings) or None,
            }.items()
            if value is not None
        }
    )
    otel.end(sent)
