"""A swapped, removed or added picture leaves the film's shared screens as the owner saw them."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from immich_memories.analysis.sources.snapshot import SNAPSHOT_NAME, source_payload
from immich_memories.api.models import AssetType
from immich_memories.operations.cut_revisions import CutEdits, CutRevision, save_revision
from immich_memories.operations.film_storyboard import film_storyboard
from immich_memories.operations.revision_render import project_revision
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.processing.editorial_timing import read_editorial_timeline
from immich_memories.processing.render_inputs import write_render_inputs
from tests.conftest import make_clip
from tests.test_editorial_owner_edits import original_params, timing_policy_for_params

# Four pictures a year apart; the second and third share a screen, as selection decided it.
_PAIR = ("chosen-1", "chosen-2")
_WIDE, _TALL = (1920, 1080), (1080, 1920)


def _picture(asset_id: str, size: tuple[int, int] = _WIDE, year: int = 2021):
    clip = make_clip(
        asset_id,
        width=size[0],
        height=size[1],
        duration=12,
        file_created_at=datetime(year, 1, 2, tzinfo=UTC),
    )
    clip.asset.type = AssetType.IMAGE
    clip.asset.width, clip.asset.height = size
    return clip


@pytest.fixture
def cut(tmp_path: Path):
    params = original_params(tmp_path)
    clips = [_picture(f"chosen-{n}", year=2020 + n) for n in range(4)]
    params = replace(
        params,
        clips=clips,
        editorial_selections=tuple(
            replace(row, render_mode="still", slot=_PAIR if row.asset_id in _PAIR else (key,))
            for row in params.editorial_selections
            for key in [row.asset_id]
        ),
    )
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    write_render_inputs(
        attempt,
        clips,
        params.editorial_selections,
        params.clip_segments,
        params.editorial_render_timing,
    )
    carriers = [
        {
            "asset_id": clip.asset.id,
            "kind": "still",
            "seconds": 4.0,
            "taken": clip.asset.local_taken_at.isoformat(),
            "slot": list(_PAIR if clip.asset.id in _PAIR else (clip.asset.id,)),
            "moment_alternatives": ["wide", "tall"] if clip.asset.id != "chosen-3" else [],
        }
        for clip in clips
    ]
    (attempt / PLAN_FILE).write_text(json.dumps({"carriers": carriers}))
    pool = [*clips, _picture("wide"), _picture("tall", _TALL), _picture("late", year=2023)]
    (attempt / SNAPSHOT_NAME).write_text(json.dumps(source_payload([c.asset for c in pool])))
    return params, attempt


_LIBRARY = {
    "wide": _picture("wide"),
    "tall": _picture("tall", _TALL),
    "late": _picture("late", year=2023),
}


def _project(cut, edits: CutEdits):
    params, attempt = cut
    revision = CutRevision(1, "2026-12-29T08:00:00Z", edits, 0.0)
    # WHY: Immich is the external boundary; the unit tier has no library to fetch from.
    return project_revision(attempt, revision, _LIBRARY.get, timing_policy_for_params(params))


def _screens(result) -> dict[str, tuple[str, ...] | None]:
    return {row.asset_id: row.slot for row in result.selections}


def test_a_picture_swapped_for_one_of_its_shape_takes_its_place_on_the_screen(cut):
    screens = _screens(_project(cut, CutEdits(swaps={"chosen-2": "wide"})))

    assert screens["chosen-1"] == screens["wide"] == ("chosen-1", "wide")


@pytest.mark.parametrize(
    "edits",
    [
        CutEdits(swaps={"chosen-0": "wide"}),
        CutEdits(swaps={"chosen-0": "tall"}),
        CutEdits(added=("late",)),
        CutEdits(removed=("chosen-0",)),
    ],
)
def test_an_edit_elsewhere_leaves_the_shared_screen_alone(cut, edits):
    """A shot that says nothing about its screen had every screen of the film decided again."""
    screens = _screens(_project(cut, edits))

    assert screens["chosen-1"] == screens["chosen-2"] == _PAIR
    assert None not in screens.values()


@pytest.mark.parametrize(
    "edits", [CutEdits(removed=("chosen-2",)), CutEdits(swaps={"chosen-2": "tall"})]
)
def test_a_partner_left_behind_has_the_screen_to_itself(cut, edits):
    screens = _screens(_project(cut, edits))

    assert screens["chosen-1"] == ("chosen-1",)
    assert _PAIR not in screens.values()


def test_a_cut_from_before_shared_screens_still_has_them_decided_at_render(cut):
    params, attempt = cut
    before = [replace(row, slot=None) for row in params.editorial_selections]
    write_render_inputs(
        attempt, params.clips, before, params.clip_segments, params.editorial_render_timing
    )

    screens = _screens(_project(cut, CutEdits(swaps={"chosen-0": "wide"}, added=("late",))))

    assert set(screens.values()) == {None}


def test_two_pictures_on_one_screen_count_once_everywhere_an_edited_cut_is_timed(cut):
    params, attempt = cut
    edits = CutEdits(swaps={"chosen-2": "wide"}, segments={"chosen-1": (0.0, 6.0)})

    result = _project(cut, edits)
    saved = save_revision(attempt, edits)
    board = film_storyboard(attempt, result.record)

    # 4 s, then one screen for the longer 6 s of its two pictures, then 4 s.
    assert saved.content_seconds == pytest.approx(14.0)
    assert board is not None and board.total_seconds == pytest.approx(14.0)
    assert board.content_budget_seconds == pytest.approx(14.0)
    # The film isn't made longer for a picture that plays beside another one.
    timeline = read_editorial_timeline(result.binding)
    assert (
        timeline.target_duration
        == read_editorial_timeline(params.editorial_render_timing).target_duration
    )


def test_a_removed_partner_leaves_its_time_to_the_picture_that_stays(cut):
    _, attempt = cut
    edits = CutEdits(removed=("chosen-1",))

    board = film_storyboard(attempt, _project(cut, edits).record)

    assert save_revision(attempt, edits).content_seconds == pytest.approx(12.0)
    assert board is not None and [shot.beside for shot in board.shots] == [False] * 3
    assert board.total_seconds == pytest.approx(12.0)
