"""Where a run is, as one record both surfaces read.

A run announces its position as a ``StageUpdate``: the phase it is in, the
stage it is on, and, for a pass that counts its work, how far through. The
attempt stores that record, the page draws a bar from its fraction, and the
terminal sets a real total so its estimate works. Neither side parses the
sentence the other shows.

The snapshot file is a side channel for the pictures a pass has most recently
finished: bounded, overwritten, a few hundred bytes however large the library.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from typing import Any

from immich_memories.progress_text import Params, Stage, catalogue_key, words
from immich_memories.security import write_secret_file
from immich_memories.tracking import timing
from immich_memories.tracking.forecast_reference import OWED
from immich_memories.tracking.phase_forecast import PhaseForecast
from immich_memories.tracking.span_progress import SpanPlan

PROGRESS_FILE = "stage-progress.private.json"

# The strip a watcher draws is a handful of pictures wide; ids beyond that are
# bytes nobody ever sees.
RECENT_ASSET_LIMIT = 12

# The two phases a cut passes through once its media is loaded: preparing the
# pictures' facts, then editing. Values match ``OperationalPhase``.
ANALYSIS_PHASE = "analysis"
SELECTION_PHASE = "selection"

_COUNTS = re.compile(r"\d+")
# The stages announced by key rather than as a preparation pass's engine name.
_KEYED = frozenset(Stage)


@dataclass(frozen=True, slots=True)
class StageUpdate:
    """One position in a run: phase, stage, and counts when the stage has them.

    `label` is a stage key (`progress_text.Stage`) or a preparation pass's engine name, and
    `params` the values its heading needs; the reader words them (`progress_text.words`).
    """

    label: str
    phase: str = SELECTION_PHASE
    done: int | None = None
    total: int | None = None
    recent_asset_ids: tuple[str, ...] = ()
    # The verb a counted stage is shown with: preparation passes prepare,
    # the editorial reads read.
    verb: str = "Preparing"
    remaining_seconds: float | None = None
    total_fraction: float | None = None
    total_remaining_seconds: float | None = None
    # The name history keeps this stage under. Labels carry counts and months, which
    # would give every run its own stage and leave nothing to estimate from.
    key: str = ""
    scope: str = ""
    pass_id: int = 0
    updated_at: float | None = None
    last_completed_at: float | None = None
    forecast: dict[str, Any] | None = None
    params: Params = field(default_factory=dict)

    @property
    def stage_key(self) -> str:
        return self.key or _COUNTS.sub("#", self.label.split(":", 1)[0]).strip()

    @property
    def identity(self) -> tuple[str, str, str, int | None, str, tuple[tuple[str, str], ...]]:
        params = tuple(sorted((name, str(value)) for name, value in self.params.items()))
        return self.phase, self.label, self.verb, self.total, self.scope, params

    @property
    def catalogue_key(self) -> str:
        """The key the reader words this stage under; "" for an English label from before keys."""
        return catalogue_key(self.label)

    @property
    def unit(self) -> str:
        """What the producer counts; a detector can check one picture more than once."""
        stage = self.label.rsplit(".", 1)[-1]
        if stage == "reused":
            return "pictures"
        if stage == "detectors":
            return "checks"
        if stage in {
            "detector_frames",
            "remote_frames",
            "clip_frames",
            "video_motion",
            "obstruction_frames",
            "motion",
        }:
            return "clips"
        if stage in {
            "previews",
            "pixels",
            "faces",
            "public_heads",
            "remote_facts",
            "captions",
            "obstruction",
        }:
            return "pictures"
        return "items"

    @property
    def remaining_label(self) -> str:
        """The same deliberately rounded stage estimate on the page and terminal."""
        seconds = self.remaining_seconds
        if seconds is None or not self.counted or self.fraction == 1:
            return ""
        amount = f"{ceil(seconds)}s" if seconds < 60 else f"{ceil(seconds / 60)}m"
        return f"~{amount} left in this stage"

    @property
    def counted(self) -> bool:
        return self.done is not None and self.total is not None

    @property
    def stage_label(self) -> str:
        """The English sentence the terminal and the run record show for this position."""
        if self.label in _KEYED:
            text = words(self.label, self.params)
            return text + (f": {self.done}/{self.total}" if self.counted else "")
        names = {
            "reused": "Reusing saved picture checks",
            "skipped_models": "Model checks not requested",
            "skipped_captions": "Descriptions not requested",
        }
        if self.label in names:
            return names[self.label] + (f": {self.done}/{self.total}" if self.total else "")
        if self.counted:
            scope, _, stage = self.label.partition(".")
            if scope in {"videos", "live_photos"}:
                subject = "video clips" if scope == "videos" else "Live Photo clips"
                activity = {
                    "detector_frames": "Sampling",
                    "remote_frames": "Checking",
                    "clip_frames": "Reading",
                    "video_motion": "Measuring motion in",
                    "obstruction_frames": "Checking for a covered lens in",
                    "previews": "Fetching previews for",
                    "detectors": "Checking",
                }.get(stage, self.verb)
                return f"{activity} {subject}: {self.done}/{self.total} {self.unit}"
            return f"{self.verb} {self.label}: {self.done}/{self.total}"
        return self.label

    @property
    def fraction(self) -> float | None:
        """How far through, or None when the stage counts nothing or its total says nothing."""
        if self.done is None or self.total is None or self.total <= 0:
            return None
        return min(1.0, max(0.0, self.done / self.total))

    def history_record(self) -> dict[str, Any]:
        """A finished processing count is not a promise that every input produced a fact."""
        return {
            "label": self.label,
            "key": self.catalogue_key,
            "params": dict(self.params),
            "done": self.done,
            "total": self.total,
            "unit": self.unit,
            "pass_id": self.pass_id,
            "scope": self.scope,
            "state": "reused"
            if self.label == "reused"
            else "processed"
            if self.fraction == 1
            else "previous",
        }

    def as_record(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "key": self.key,
            "scope": self.scope,
            "pass_id": self.pass_id,
            "updated_at": self.updated_at,
            "last_completed_at": self.last_completed_at,
            "forecast": self.forecast,
            "label": self.label,
            "params": dict(self.params),
            "done": self.done,
            "total": self.total,
            "verb": self.verb,
            "remaining_seconds": self.remaining_seconds,
            "total_fraction": self.total_fraction,
            "total_remaining_seconds": self.total_remaining_seconds,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any] | None) -> StageUpdate | None:
        if not isinstance(record, Mapping) or "label" not in record:
            return None
        try:
            done = record.get("done")
            total = record.get("total")
            return cls(
                label=str(record["label"]),
                params=_params(record.get("params")),
                key=str(record.get("key") or ""),
                scope=str(record.get("scope") or ""),
                pass_id=int(record.get("pass_id") or 0),
                updated_at=record.get("updated_at"),
                last_completed_at=record.get("last_completed_at"),
                forecast=record.get("forecast"),
                phase=str(record.get("phase") or SELECTION_PHASE),
                done=None if done is None else int(done),
                total=None if total is None else int(total),
                recent_asset_ids=tuple(str(v) for v in record.get("recent_asset_ids") or ()),
                verb=str(record.get("verb") or "Preparing"),
                remaining_seconds=record.get("remaining_seconds"),
                total_fraction=record.get("total_fraction"),
                total_remaining_seconds=record.get("total_remaining_seconds"),
            )
        except (ValueError, TypeError):
            return None


def _params(value: object) -> dict[str, str | int]:
    if not isinstance(value, Mapping):
        return {}
    return {str(k): v for k, v in value.items() if isinstance(v, (str, int))}


class StageClock:
    """Measure only work observed in this stage; never borrow another pass's rate.

    ``items`` is the run's picture count. Stage spans are kept in that unit, whatever the
    stage itself counts (packs, calls), so the next run can scale them by its own pictures.
    ``owed``, the pictures that still owed preparation when the run began, rides on its
    preparation spans, so a later run is charged only for the pictures it owes (#3210).
    """

    def __init__(
        self,
        *,
        plan: SpanPlan | None = None,
        items: int | None = None,
        owed: int | None = None,
        forecast: PhaseForecast | None = None,
        future: Mapping[str, float | None] | None = None,
    ) -> None:
        durations = {}
        for phase in (ANALYSIS_PHASE, SELECTION_PHASE):
            weights = [
                value
                for key, value in (plan.weights if plan else {}).items()
                if key.startswith(f"stage.{phase}.")
            ]
            durations[phase] = sum(weights) if weights else None
        collected = timing.active()
        request = collected.diagnostics.get("progress_request", {}) if collected else {}
        skipped = set()
        if request.get("film"):
            durations.update(dict.fromkeys(("download", "assembly", "music", "check", "upload")))
            durations.update(future or {})
            if request.get("no_music"):
                skipped.add("music")
            if not request.get("upload"):
                skipped.add("upload")
            if request.get("worker"):
                skipped.add("download")
        self._forecast = forecast or PhaseForecast(
            durations,
            target="film" if request.get("film") else "cut",
            skipped=skipped,
        )
        if collected is not None:
            collected.forecast = self._forecast
        self._previous: StageUpdate | None = None
        self._started = 0.0
        self._baseline = 0
        self._plan = plan
        self._items = items
        self._owed = owed
        self._total_fraction = 0.0
        self._pass_id = 0
        self._seen: set[str] = set()
        self._known_stages = set(plan.weights) if plan else set()
        self._last_completed_at: float | None = None

    def finish(self, now: float | None = None) -> None:
        """Keep the last stage too, including when its enclosing attempt failed."""
        if self._previous is not None and (collected := timing.active()) is not None:
            update = self._previous
            owed = self._owed if update.phase == ANALYSIS_PHASE else None
            collected.interval(
                _span_name(update),
                self._started,
                (timing.clock() if now is None else now) - self._started,
                self._items,
                attributes=None if owed is None else {OWED: owed},
            )
        self._previous = None

    def complete(self) -> dict[str, Any]:
        """Persist completion only when the attempt owner saved its cut."""
        now = timing.clock()
        self._forecast.complete_cut(now=now)
        return self._forecast.snapshot(now=now)

    def _begin_pass(self, update: StageUpdate, now: float) -> None:
        previous = self._previous
        if (
            previous is None
            or previous.identity != update.identity
            or (update.done or 0) < (previous.done or 0)
        ):
            self.finish(now)
            name = _span_name(update)
            # A repeat, changed workload or new stage invalidates the old run's plan.
            if name in self._seen or name not in self._known_stages:
                self._plan = None
                self._forecast.invalidate(update.phase)
            self._seen.add(name)
            self._started = now
            self._baseline = update.done or 0
            self._pass_id += 1

    def _measure_phase(self, update: StageUpdate, remaining: float | None, now: float) -> None:
        # The current rate replaces only this pass's history, never another producer's cost.
        partial = True
        name = _span_name(update)
        if remaining is not None and self._plan and name in self._plan.weights:
            names = list(self._plan.weights)
            remaining += sum(
                self._plan.weights[key]
                for key in names[names.index(name) + 1 :]
                if key.startswith(f"stage.{update.phase}.")
            )
            partial = False
        self._forecast.measure_remaining(update.phase, remaining, now=now, partial=partial)

    def measure(self, update: StageUpdate) -> StageUpdate:
        now = timing.clock()
        previous = self._previous
        self._forecast.enter(update.phase, now=now)
        stamp = datetime.now(UTC).timestamp()
        self._begin_pass(update, now)
        if update.done and (
            previous is not None
            and previous.identity == update.identity
            and update.done > (previous.done or 0)
        ):
            self._last_completed_at = stamp
        self._previous = update
        completed = (update.done or 0) - self._baseline
        remaining = None
        if completed > 0 and update.total and update.done is not None:
            remaining = (now - self._started) * max(0, update.total - update.done) / completed
        estimate = (
            self._plan.estimate(
                _span_name(update),
                fraction=update.fraction if update.fraction is not None else 0.0,
                remaining=remaining,
            )
            if self._plan
            else None
        )
        if estimate is not None and estimate.fraction >= 1.0:
            self._plan = None
            self._forecast.invalidate(update.phase)
            estimate = None
        if estimate is not None:
            self._total_fraction = max(self._total_fraction, estimate.fraction)
        self._measure_phase(update, remaining, now)
        return replace(
            update,
            pass_id=self._pass_id,
            updated_at=stamp,
            last_completed_at=self._last_completed_at,
            forecast=self._forecast.snapshot(now=now),
            remaining_seconds=remaining,
            total_fraction=self._total_fraction if self._plan and self._plan.weights else None,
            total_remaining_seconds=estimate.remaining_seconds if estimate else None,
        )


def _span_name(update: StageUpdate) -> str:
    return f"stage.{update.phase}.{update.stage_key}"


# The run's stage sink, reachable from layers that never see the `on_stage`
# callback: the model gateways and the structure planner announce through it.
# A context variable rather than a global, so two cuts in one process (two web
# sessions) never hear each other; the gateway's sync bridge copies the context
# onto its helper thread.
_STAGE_SINK: ContextVar[Callable[[StageUpdate], None] | None] = ContextVar(
    "stage_sink", default=None
)


@contextmanager
def announcing_stages(on_stage: Callable[[StageUpdate], None] | None) -> Iterator[None]:
    """Route every `announce_stage` inside the block to `on_stage`."""
    global _run_sink
    token = _STAGE_SINK.set(on_stage)
    before, _run_sink = _run_sink, on_stage
    try:
        yield
    finally:
        _run_sink = before
        _STAGE_SINK.reset(token)


_last_stage: StageUpdate | None = None


def last_announced_stage() -> StageUpdate | None:
    """Where the run had got to, for an error that carries no message of its own.

    Deliberately a module global, not a context variable: the text requests run on their
    own thread with a copied context, so a value set there never reaches the error
    boundary that has to print something.
    """
    return _last_stage


# The same sink for the threads that read from Immich, which a context variable does not
# follow. One cut runs per process.
_run_sink: Callable[[StageUpdate], None] | None = None


def announce_from_any_thread(update: StageUpdate) -> None:
    """`announce_stage` for a thread the run started without its context; never raises."""
    if _run_sink is not None:
        with contextlib.suppress(Exception):
            _run_sink(update)


def announce_stage(update: StageUpdate) -> None:
    """Tell the run where it is, if anyone is listening; never raises."""
    global _last_stage
    _last_stage = update
    sink = _STAGE_SINK.get()
    if sink is None:
        return
    with contextlib.suppress(Exception):
        sink(update)


class StageProgressWriter:
    """Gather finished asset ids cheaply; write only when a stage publishes.

    ``note_asset`` sits on the per-asset path and touches memory only.
    ``publish`` is called on the same throttle the stage label already uses, so
    the write rate follows the run's batch size rather than its library size.
    """

    def __init__(
        self, directory: Callable[[], Path], limit: int = RECENT_ASSET_LIMIT, *, scope: str = ""
    ) -> None:
        self._directory = directory
        self._scope = scope
        self._recent: deque[str] = deque(maxlen=limit)

    def note_asset(self, asset_id: str) -> None:
        self._recent.append(asset_id)

    def publish(self, label: str, done: int, total: int) -> StageUpdate:
        """Write the snapshot and return the record the caller announces."""
        progress = StageUpdate(
            label, ANALYSIS_PHASE, done, total, tuple(self._recent), scope=self._scope
        )
        payload = progress.as_record() | {"recent_asset_ids": list(progress.recent_asset_ids)}
        # A file nobody renders from is not worth failing a cut that is
        # otherwise fine, so a display write never propagates.
        with contextlib.suppress(OSError):
            write_secret_file(self._directory() / PROGRESS_FILE, json.dumps(payload))
        return progress


def read_stage_progress(directory: Path | None) -> StageUpdate | None:
    """The last published snapshot, or None when there is none to read yet."""
    if directory is None:
        return None
    try:
        record = json.loads((directory / PROGRESS_FILE).read_text())
    except (OSError, ValueError):
        return None
    progress = StageUpdate.from_record(record)
    return progress if progress is not None and progress.counted else None


def started_before(record: Mapping[str, Any], since: datetime | None) -> bool:
    if since is None:
        return False
    try:
        started = datetime.fromisoformat(str(record.get("started_at") or ""))
    except ValueError:
        return False
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return started < since


def read_latest_attempt(
    root: Path | None, since: datetime | None = None, *, lease_ttl: float = 0.0
) -> dict[str, Any] | None:
    """The newest attempt under a cut key, its liveness read from the lease.

    An attempt started before `since` belongs to an earlier cut of the same
    brief and reads as no attempt at all. `lease_ttl` lets a poller reuse a liveness probe.
    """
    # WHY local: editorial_attempt records StageUpdate from this module.
    from immich_memories.operations.editorial_attempt import LATEST_ATTEMPT, read_editorial_attempt

    if root is None:
        return None
    pointer = root / LATEST_ATTEMPT
    if not pointer.is_file():
        return None
    try:
        directory = Path(json.loads(pointer.read_text())["directory"])
        record = read_editorial_attempt(directory, lease_ttl=lease_ttl)
    except (OSError, ValueError, KeyError):
        return None
    if started_before(record, since):
        return None
    return record | {"directory": str(directory)}


def live_progress_of(record: Mapping[str, Any] | None) -> StageUpdate | None:
    """The numbers the attempt is reporting right now, read from its own record.

    Going through the record rather than the session's own key is what makes a
    reload rejoin the bar exactly where it rejoins the rows. A stage that counts
    nothing carries no numbers, so a finished per-asset pass never leaves a
    full bar under a row that has moved on to other work.
    """
    progress = StageUpdate.from_record((record or {}).get("progress"))
    return progress if progress is not None and progress.counted else None


def recent_pictures_of(record: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The pictures the attempt's last counted pass finished most recently."""
    directory = (record or {}).get("directory")
    snapshot = read_stage_progress(Path(directory)) if directory else None
    return snapshot.recent_asset_ids if snapshot is not None else ()
