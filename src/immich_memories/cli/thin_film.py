"""An automatic film too thin to send stops at its cut, before anything renders.

A film somebody asks for is made however short it comes out. Automation chose this one itself,
so it says there is nothing worth a film instead, and tries its next candidate. The runner marks
the films it chose with `--decline-thin-film`; one picked by hand from the suggestions
carries no mark.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

import click

from immich_memories.cli._helpers import print_info
from immich_memories.cli.declined_period import end_run_without_a_film, nothing_worth_a_film_message

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.smart_pipeline import PipelineResult
    from immich_memories.planning.auto_duration import DurationDecision
    from immich_memories.timeperiod import DateRange

DECLINE_THIN_FLAG = "--decline-thin-film"
_CHOSEN_BY_AUTOMATION = "immich_memories.decline_thin_film"


def _remember(ctx: click.Context, _param: click.Parameter, value: bool) -> None:
    ctx.meta[_CHOSEN_BY_AUTOMATION] = value


# Read from the command's context at the cut: every route to a film passes there, and none of
# them has anything else to do with the mark.
decline_thin_option = click.option(
    DECLINE_THIN_FLAG,
    is_flag=True,
    default=False,
    hidden=True,
    expose_value=False,
    callback=_remember,
)


def automation_chose_this_film() -> bool:
    """Whether the runner picked this film, rather than somebody asking for it."""
    ctx = click.get_current_context(silent=True)
    return ctx is not None and bool(ctx.meta.get(_CHOSEN_BY_AUTOMATION))


def stop_for_thin_cut(
    result: PipelineResult,
    *,
    decision: DurationDecision,
    memory_type: str | None,
    title_seconds: float,
    date_range: DateRange,
) -> None:
    """End the run as a declined film when automation chose it and its cut is too thin."""
    if not automation_chose_this_film():
        return
    from immich_memories.planning.auto_duration import automatic_film_floor

    floor = automatic_film_floor(decision, memory_type=memory_type, title_seconds=title_seconds)
    shown = selected_content_seconds(result)
    if shown >= floor:
        return
    shots = len(result.selected_clips)
    reason = (
        f"the cut holds {shots} {'shot' if shots == 1 else 'shots'} and {int(shown)} s, "
        f"an automatic film like this one needs {floor:.0f} s"
    )
    print_info(nothing_worth_a_film_message(date_range, {"no_selection_reason": reason}))
    end_run_without_a_film()
    sys.exit(0)


def selected_content_seconds(result: Any) -> float:
    """What the cut shows, as the planner counted it: shots sharing a screen count once."""
    from immich_memories.analysis.judgments.json_numbers import exact_number

    recorded = (result.stats.get("editorial_duration_realization") or {}).get(
        "selected_content_seconds"
    )
    if (seconds := exact_number(recorded)) is not None:
        return float(seconds)
    return sum(end - start for start, end in result.clip_segments.values())
