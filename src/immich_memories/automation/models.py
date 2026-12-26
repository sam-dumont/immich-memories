"""Typed values returned and persisted by smart automation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.automation.candidates import MemoryCandidate
from immich_memories.operations.phases import OperationalPhase

if TYPE_CHECKING:
    from immich_memories.automation.library_fill import FillReport


class AutoOutcome(StrEnum):
    """Lifecycle outcomes for one automation attempt."""

    RUNNING = "running"
    SKIPPED = "skipped"
    DRY_RUN = "dry_run"
    COMPLETED = "completed"
    FAILED = "failed"


# The skip that is a decision about today's film, unlike a cooldown or a held lease.
NO_ELIGIBLE_CANDIDATES = "no eligible candidates"
# A period the child read and judged not worth a film (#2209): a skipped attempt whose
# reason starts here, so history and the daily timer can tell it from a cooldown skip.
DECLINED_REASON = "nothing worth a film"
# Skips that decided nothing about today: the timer tries again once they no longer hold.
COOLDOWN_ACTIVE = "cooldown active"
ALREADY_RUNNING = "automation already running"
# A dry run is marked from its start, so a check still running is never read as the day's run.
DRY_RUN_MARK = " (dry run)"
# A chosen candidate that was gone by the time it ran: nothing was tried for today.
STALE_CANDIDATE_REASON = "Candidate is no longer eligible"
# An attempt whose process died before it could finish (#2366).
INTERRUPTED_REASON = "interrupted: the process running it stopped before it finished"


class AutoAction(StrEnum):
    """Work selected for one automation invocation."""

    DELIVERY_RETRY = "delivery_retry"
    GENERATION = "generation"


@dataclass(frozen=True)
class AutoRejection:
    """One bounded, machine-readable hard-variety rejection."""

    category: str
    memory_key: str
    rule: str


@dataclass(frozen=True)
class PassedOver:
    """A candidate the run tried and left: its period held too little for a film."""

    category: str
    memory_key: str
    reason: str


@dataclass(frozen=True)
class AutoRunResult:
    """Terminal result reported by one smart automation invocation."""

    outcome: AutoOutcome
    reason: str
    action: AutoAction | None = None
    candidate: MemoryCandidate | None = None
    run_id: str | None = None
    output_path: Path | None = None
    error: str | None = None
    recent_categories: tuple[str, ...] = ()
    rejections: tuple[AutoRejection, ...] = ()
    # What the run tried before this result, best first.
    passed_over: tuple[PassedOver, ...] = ()
    # What the library preparation after the film did (`automation.library_fill`), if it ran.
    library_fill: FillReport | None = None
    # The film's coded warnings about shots an Immich outage cost it.
    lost_shots: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProcessResult:
    """Bounded output captured from the generation process."""

    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class AutomationAttempt:
    """Durable state for one daily automation decision."""

    id: str
    started_at: datetime
    finished_at: datetime | None
    outcome: AutoOutcome
    reason: str
    candidate_category: str | None = None
    memory_type: str | None = None
    memory_key: str | None = None
    run_id: str | None = None
    error: str | None = None
    last_phase: OperationalPhase | None = None
    phase_events: list[dict[str, Any]] = field(default_factory=list)
    # Started on purpose, outside the schedule: neither the cooldown nor the timer counts it.
    forced: bool = False
