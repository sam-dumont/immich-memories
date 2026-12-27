"""The pages that show a cut picture by picture also say which pictures a group shows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
from immich_memories.analysis.dynamic.units import DynamicPlan, Need, Picture, Unit, plan_record
from immich_memories.operations.candidate_fates import CandidateFates
from immich_memories.operations.groups_in_cut import groups_in_cut
from immich_memories.operations.storyboard import read_storyboard, storyboard_lines


@pytest.fixture
def attempt(tmp_path: Path) -> Path:
    """A cut of two photos; the second one plays in a wall with two pictures it doesn't have."""
    carriers = [
        {"asset_id": key, "kind": "still", "seconds": 4.0, "taken": f"2024-06-0{day}T10:00:00"}
        for key, day in (("alone", 1), ("chosen", 2))
    ]
    (tmp_path / "plan.private.json").write_text(json.dumps({"carriers": carriers}))
    wall = Unit(
        "group",
        (Picture("chosen", enters=0.0), Picture("a", "extra", 4.0), Picture("b", "extra", 5.0)),
        effect="wall",
        beats=12.0,
        needs=(Need(3, 10.0, 12.0),),
        leaves=9.0,
    )
    record = plan_record(DynamicPlan((wall,), seed=1, beat_seconds=0.6))
    (tmp_path / DYNAMIC_PLAN_FILE).write_text(json.dumps(record))
    return tmp_path


def test_the_storyboard_counts_the_pictures_shown_with_a_shot(attempt: Path) -> None:
    board = read_storyboard(attempt)

    assert board is not None
    assert {shot.asset_id: shot.together for shot in board.shots} == {"alone": 0, "chosen": 2}
    assert [line.strip() for line in storyboard_lines(board)].count(
        "Shown with 2 other pictures"
    ) == 1


def test_the_pool_says_where_a_group_shows_a_picture_the_cut_does_not_have(attempt: Path) -> None:
    board = read_storyboard(attempt)
    assert board is not None
    time = next(shot.timecode for shot in board.shots if shot.asset_id == "chosen")

    fates = CandidateFates.read(attempt)

    assert fates.describe("a") == f"Shown with other pictures of the cut at {time}"
    assert fates.describe("chosen").startswith("In the cut at")


@pytest.mark.parametrize("left", [None, "{", '{"format": "dynamic-plan-v1", "units": []}'])
def test_a_missing_or_damaged_plan_only_means_no_groups(attempt: Path, left: str | None) -> None:
    plan = attempt / DYNAMIC_PLAN_FILE
    if left is None:
        plan.unlink()
    else:
        plan.write_text(left)

    assert groups_in_cut(attempt) == ()
    board = read_storyboard(attempt)
    assert board is not None and [shot.together for shot in board.shots] == [0, 0]
