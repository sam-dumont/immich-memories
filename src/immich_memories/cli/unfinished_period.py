"""The CLI's side of the unfinished-period rule (`immich_memories.unfinished_period`)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import click

from immich_memories.cli._helpers import print_warning
from immich_memories.cli.progress_file import write_progress
from immich_memories.timeperiod import DateRange
from immich_memories.unfinished_period import OVERRIDE_FLAG, refusal, unfinished_until


def check_unfinished_period(
    memory_type: str | None,
    date_ranges: Sequence[DateRange],
    *,
    allowed: bool,
    source: str = "cli",
    progress_file: Path | None = None,
    today: date | None = None,
) -> dict[str, str]:
    """Refuse a film of a period that is not over, unless this one command allows it.

    The refusal also lands in ``progress_file`` for a watcher such as the web client, which
    offers the override from there. An allowed one is warned about and returns the line
    the run records, so its report says the film was made early on purpose. Automation
    (``source="auto"``) can never allow it.
    """
    if allowed and source == "auto":
        raise click.UsageError(
            f"{OVERRIDE_FLAG} is for a person asking for one film; automation never sets it"
        )
    ready = unfinished_until(memory_type, (r.end for r in date_ranges), today or date.today())
    if ready is None:
        return {}
    period = max(date_ranges, key=lambda r: r.end)
    label = period.description
    if not allowed:
        write_progress(
            progress_file,
            {
                "unfinished_period": {
                    "label": label,
                    "ready_on": ready.isoformat(),
                    "start": period.start.date().isoformat(),
                    "end": period.end.date().isoformat(),
                }
            },
        )
        raise click.UsageError(refusal(label, ready))
    print_warning(f"{label} is not over yet; making it anyway ({OVERRIDE_FLAG}), ending today")
    return {
        "unfinished_period": (
            f"made before {label} was over (filmable from {ready.isoformat()}) with {OVERRIDE_FLAG}"
        )
    }
