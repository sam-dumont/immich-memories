"""A run reports the promises its finished film breaks, never those only its draft broke."""

from dataclasses import replace

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure import cut_invariants
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.db import open_store
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.tracking.run_observations import observe_run
from tests.test_editorial_duration_planner_integration import source

STARRED = "picture-003"
# The suite makes a broken promise fail a test; here it has to reach the run's record instead.
REPORT = cut_invariants.report_violations


def _run_warnings(tmp_path, *, finished_film_keeps_it: bool) -> list[str]:
    """Plan a film whose draft leaves a moving Live Photo still, and read the run's record."""
    captured = source(tmp_path, seconds=60, pictures=24)
    captured.assets[STARRED].is_favorite = True
    captured.assets[STARRED].live_photo_video_id = "clip"

    def left_still(residual):
        """The clip was measured, and the shot stays a still whatever came out."""
        return lambda shots: (
            [s | {"residual": residual} if s["asset_id"] == STARRED else s for s in shots],
            {},
        )

    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda _: None,
        # WHY: measuring a clip downloads it.
        resolve_motion=left_still(90.0),
    )

    # WHY: evidence acquisition is the boundary; both planning passes and their checks are real.
    def refine(current, draft):
        measured = left_still(0.0 if finished_film_keeps_it else 90.0)
        # The refinement writes beside the draft, in the film's own folder.
        return (
            replace(current, artifact_dir=captured.artifact_dir),
            replace(ports, draft=draft, resolve_motion=measured),
        )

    store = open_store()
    with observe_run(store, source="manual", capture_system=False) as tracker:
        plan = plan_structure(captured, replace(ports, refine=refine)).plan
    assert STARRED in {c["asset_id"] for c in plan["carriers"]}
    run = RunDatabase(store).get_run(tracker.run_id)
    assert run is not None
    return [w for w in run.warnings if "live_motion_plays broken" in w]


@pytest.mark.parametrize(("keeps_it", "reported"), [(True, 0), (False, 1)])
def test_the_run_record_carries_the_finished_cuts_checks_only(
    tmp_path, monkeypatch, keeps_it, reported
):
    monkeypatch.setattr(cut_invariants, "report_violations", REPORT)
    assert len(_run_warnings(tmp_path, finished_film_keeps_it=keeps_it)) == reported
