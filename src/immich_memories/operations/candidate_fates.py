"""Pool outcomes read from the same saved evidence as ``runs why``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from immich_memories.analysis.corpus.trace import Trace
from immich_memories.analysis.runtime.left_out import NOT_IN_PLAN
from immich_memories.automation.reasons import Reason, because, named
from immich_memories.operations.groups_in_cut import groups_in_cut
from immich_memories.operations.reader_words import stage_words
from immich_memories.operations.storyboard import TRACE_FILE, Storyboard, read_storyboard

# Each wording is a reason: the English the terminal prints, and the template and values the web
# client words in the reader's language (the templates are registered in web/src/lib/reasons.ts).
_UNRECORDED = named("Outcome not recorded for this cut")
_NO_REASON = "No reason recorded"


def _stage(name: str) -> Reason:
    return named(stage_words(name))


def read_trace(attempt_dir: Path) -> Trace | None:
    """Read the decision log beside the plan; older runs may have none."""
    path = attempt_dir / TRACE_FILE
    return Trace.from_dict(json.loads(path.read_text())) if path.is_file() else None


def _trace_outcomes(trace: Trace) -> dict[str, Reason]:
    """Every outcome the saved log carries, later decisions overriding earlier ones.

    This is a second walk over the same evidence as ``Trace.story_of``, which
    answers for one asset at a time and in the terminal's words. Folding them
    into one derivation is worth doing and is deliberately not done here.
    """
    outcomes = dict.fromkeys(trace.clips, _UNRECORDED)
    _pass_outcomes(trace, outcomes)
    _stage_outcomes(trace, outcomes)
    _outside_outcomes(trace, outcomes)
    return outcomes


def _pass_outcomes(trace: Trace, outcomes: dict[str, Reason]) -> None:
    for pass_trace in trace.editorial_passes:
        for asset_id in pass_trace.input_ids:
            outcomes.setdefault(asset_id, _UNRECORDED)
        for decision in pass_trace.rejected:
            outcomes[decision.asset_id] = because(
                "Left out at {stage}: {reason}",
                stage=_stage(pass_trace.name),
                reason=named(decision.reason or _NO_REASON),
            )
        for decision in pass_trace.unresolved:
            outcomes[decision.asset_id] = because(
                "Undecided at {stage}: {reason}",
                stage=_stage(pass_trace.name),
                reason=named(decision.reason or _NO_REASON),
            )


def _outside_outcomes(trace: Trace, outcomes: dict[str, Reason]) -> None:
    """Name the pictures a pass kept that the editor was never given.

    The editor receives only this memory's material (a spotlight's, say, holds only the pictures
    its person is in); the rest stop after the last pass that saw them, with no stage to name.
    """
    last_pass: dict[str, str] = {}
    for pass_trace in trace.editorial_passes:
        for asset_id in pass_trace.input_ids:
            last_pass[asset_id] = pass_trace.name
    for asset_id, name in last_pass.items():
        if asset_id not in trace.clips and outcomes.get(asset_id) == _UNRECORDED:
            outcomes[asset_id] = because(
                "Outside this memory: kept by {stage}, never offered to the editor",
                stage=_stage(name),
            )


def _stage_outcomes(trace: Trace, outcomes: dict[str, Reason]) -> None:
    """Name the stage that dropped a picture no editorial pass objected to.

    The last stage is the plan itself: everything it did not keep is out, and
    the pictures every pass kept land here with no pass to name. Pictures a
    pass already rejected are in these `lost_ids` too, and keep that pass's
    reason: the stage is only counting the same drop one level down.
    """
    final = trace.stages[-1].name if trace.stages else None
    for stage in trace.stages:
        for asset_id in stage.lost_ids:
            if outcomes.get(asset_id, _UNRECORDED) != _UNRECORDED:
                continue
            unstated = NOT_IN_PLAN if stage.name == final else _NO_REASON
            outcomes[asset_id] = because(
                "Left out at {stage}: {reason}",
                stage=_stage(stage.name),
                reason=named(stage.notes.get(asset_id) or unstated),
            )


@dataclass(frozen=True)
class CandidateFates:
    board: Storyboard | None
    trace: Trace | None
    outcomes: dict[str, Reason]
    fallback: str

    @classmethod
    def read(cls, attempt_dir: Path | None, board: Storyboard | None = None) -> CandidateFates:
        """Take one snapshot per pool page, keeping ticks independent of saved decisions.

        `board` is the cut at its film's times, when the caller knows the run.
        """
        if attempt_dir is None:
            # Before the first cut there is nothing to say about any picture.
            # A placeholder repeated under every thumbnail in the pool is not
            # nothing: it is a line claiming evidence is missing when none is due.
            return cls(None, None, {}, "")
        board, trace = board or read_storyboard(attempt_dir), read_trace(attempt_dir)
        outcomes = _trace_outcomes(trace) if trace else {}
        for shot in board.shots if board else ():
            outcomes[shot.asset_id] = (
                because(
                    "In the cut at {time}: {reason}", time=shot.timecode, reason=named(shot.reason)
                )
                if shot.reason
                else because("In the cut at {time}", time=shot.timecode)
            )
        starts = {shot.asset_id: shot.timecode for shot in board.shots} if board else {}
        for group in groups_in_cut(attempt_dir):
            time = next((starts[key] for key in group.shots if key in starts), None)
            if time is not None:
                shown = because("Shown with other pictures of the cut at {time}", time=time)
                # Earlier shots keep their own time even when the closing wall repeats them.
                outcomes.update(dict.fromkeys(set(group.extra) - starts.keys(), shown))
        fallback = named("Not in this cut's pool") if trace else _UNRECORDED
        return cls(board, trace, outcomes, fallback)

    def reachable(self, asset_id: str) -> bool:
        """Whether a tick on this picture can reach the next cut: the editor received it.

        Without a decision log (an older cut) every picture is given the benefit of the doubt.
        """
        if self.trace is None:
            return True
        in_cut = self.board is not None and any(s.asset_id == asset_id for s in self.board.shots)
        return in_cut or asset_id in self.trace.clips

    def describe(self, asset_id: str) -> str:
        """This picture's final outcome, never inferred from the current ticks.

        Empty when no cut has been made yet: there is no outcome to report and
        no label to hold a place for.
        """
        return self.outcomes.get(asset_id, self.fallback)
