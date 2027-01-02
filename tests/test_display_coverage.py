"""Coverage of recorded video with visible gauges in a finished cut."""

from datetime import datetime

import pytest

from immich_memories.analysis.structure.finishing import PlanRun, demote_edited_exports
from immich_memories.api.models import AssetType
from tests.conftest import make_asset
from tests.test_edited_exports import DAY, PORTS, _shot


def test_a_photo_just_after_the_recording_covers_a_display_across_a_moment_boundary():
    # The cut uses only the first few seconds of this long recording.
    clip = _shot("clip", 1, raw_seconds=170, event="race")
    photo = _shot("outside", 4, kind="still", moment="next", event="race")
    run = PlanRun(carriers=[clip, photo])
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [],
        admits=lambda _row, _cut: True,
        motion_residuals={"clip": {"fixed_display": True}},
    )
    assert run.carriers == [photo]
    assert [row["asset_id"] for row in run.cut_carriers if row.get("fixed_display")] == ["clip"]


def _recorded_cut(*, selected, distant=False, admitted=True):
    clip = _shot("clip", 1, raw_seconds=80, event="race")
    photo = _shot("outside", 6, kind="still", moment="next", event="race")
    assets = {
        row["asset_id"]: make_asset(
            row["asset_id"], file_created_at=datetime.fromisoformat(row["taken"])
        )
        for row in (clip, photo)
    }
    assets["outside"].type = AssetType.IMAGE
    for asset in assets.values():
        asset.exif_info.latitude = 0.0
        asset.exif_info.longitude = 0.0
    assets["outside"].exif_info.longitude = 0.2 if distant else 0.005
    run = PlanRun(carriers=[clip, photo] if selected else [clip])
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [] if selected else [("story", photo)],
        admits=lambda _row, _cut: admitted,
        motion_residuals={"clip": {"fixed_display": True}},
        assets=assets,
    )
    return [c["asset_id"] for c in run.carriers]


def test_an_outside_photo_in_the_same_time_and_place_covers_a_different_editorial_moment():
    assert _recorded_cut(selected=True) == ["outside"]
    assert _recorded_cut(selected=True, distant=True) == ["clip", "outside"]


def test_an_unselected_photo_covers_the_same_stretch_only_when_admitted():
    assert _recorded_cut(selected=False) == ["outside"]
    assert _recorded_cut(selected=False, distant=True) == ["clip"]
    assert _recorded_cut(selected=False, admitted=False) == ["clip"]


def test_when_a_display_returns_as_the_only_view_its_draft_removal_is_retired():
    first, other = _shot("first", 1), _shot("other", 2, depth=True)
    run = PlanRun(carriers=[first, other])

    def finish():
        demote_edited_exports(
            run,
            PORTS,
            replacements_for=lambda _c: [],
            admits=lambda _row, _cut: True,
            motion_residuals=dict.fromkeys(("first", "other"), {"fixed_display": True}),
        )

    finish()
    assert [row["asset_id"] for row in run.cut_carriers] == ["other"]
    run.carriers = [other]
    run.cut_carriers.append(first | {"review_stage": "better-video"})
    finish()
    assert [row["asset_id"] for row in run.carriers] == ["other"]
    assert [row["asset_id"] for row in run.cut_carriers] == ["first"]


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "video"},
        {"kind": "live-motion", "video_ids": ["clip"]},
        {"event": "party"},
        {"story_episode": "S002"},
        {"taken": f"{DAY}T10:08:00+00:00"},
        {"taken": f"{DAY}T10:02:00"},
    ],
)
def test_keeping_a_display_without_a_separate_photo_of_that_stretch(change):
    clip = _shot("clip", 1, raw_seconds=170, event="race")
    other = _shot("outside", 4, kind="still", moment="next", event="race") | change
    run = PlanRun(carriers=[clip, other])
    demote_edited_exports(
        run,
        PORTS,
        replacements_for=lambda _c: [],
        admits=lambda _row, _cut: True,
        motion_residuals={"clip": {"fixed_display": True}},
    )
    assert [row["asset_id"] for row in run.carriers if row.get("fixed_display")] == ["clip"]
