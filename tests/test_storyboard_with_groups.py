"""Before a film exists, its storyboard has the times and the length its groups give it."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut, join_overlaps
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan, read_dynamic_plan
from immich_memories.analysis.dynamic.speed_ramps import SPEED_RAMP
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.generate_music_first import planned_film
from immich_memories.operations.film_storyboard import film_storyboard
from immich_memories.operations.storyboard import PLAN_FILE, read_storyboard
from immich_memories.processing.editorial_timing import read_editorial_timeline
from immich_memories.processing.join_policy import clip_facts
from tests.test_dynamic_film import _clips, cut, extra_pictures_are_there, wall  # noqa: F401
from tests.test_dynamic_fit import day, faces, shot
from tests.test_dynamic_plan import Maker
from tests.test_group_material import vetted

pytestmark = pytest.mark.usefixtures("effects_on")


def _planned(params, maker) -> None:
    """Keep a plan made as the app makes it: on the cut with the fades and the room it has."""
    clips = _clips(params)
    policy = params.editorial_render_timing["policy"]
    fade = policy["transition_duration"]
    overlaps = join_overlaps([clip_facts(clip) for clip in clips], policy["transition"], fade)
    shots = tuple(
        CutShot(
            clip.asset_id,
            clip.duration,
            moving=not clip.is_photo,
            overlap_after=overlap,
            taken_at=day(n),
        )
        for n, (clip, overlap) in enumerate(zip(clips, overlaps, strict=True))
    )
    allowed = read_editorial_timeline(params.editorial_render_timing).shots_on_screen
    extras = {key for unit in maker.proposed for key in unit.extra}
    keep_dynamic_plan(
        lambda: DynamicStep(7, [maker], vetted(*extras)),
        lambda: SettledCut(shots, 5.0, allowed_seconds=allowed),
        params.editorial_attempt_dir,
    )
    assert read_dynamic_plan(params.editorial_attempt_dir).units


@pytest.fixture
def saved(cut):  # noqa: F811
    """The saved cut of fourteen photos with everything a storyboard reads of it."""
    params, attempt = cut
    carriers = [
        {
            "asset_id": clip.asset.id,
            "kind": "video" if clip.asset.id == "chosen-3" else "still",
            "seconds": 4.0,
            "taken": clip.asset.local_taken_at.isoformat(),
        }
        for clip in params.clips
    ]
    plan = {"carriers": carriers, "render_timing": params.editorial_render_timing}
    (attempt / PLAN_FILE).write_text(json.dumps(plan))
    return params, attempt


@pytest.mark.parametrize(
    "units",
    [
        [],
        [wall(6, 7, 8, least=30, comfortable=32)],
        [wall(1, least=20, comfortable=22), wall(10, 11, least=14, comfortable=16)],
        [faces("opening")],
        [faces("after", "chosen-9", taken=day(9.5).isoformat())],
        [faces("ending"), wall(4, 5)],
        [replace(shot("chosen-3", seconds=3.0), effect=SPEED_RAMP)],
    ],
    ids=["none", "three", "two walls", "opening", "beside", "ending", "speed ramp"],
)
def test_it_is_as_long_as_the_film_its_song_is_made_for(saved, tmp_path, units):
    params, attempt = saved
    if units:
        _planned(params, Maker(*units))

    board = read_storyboard(attempt)

    *_, planned, layout = planned_film(params, tmp_path)
    assert board is not None and layout is not None
    assert board.film_seconds == pytest.approx(planned, abs=0.05)
    starts = {row.asset_id: row.start for row in board.shots}
    joins = {key: at for key, at in layout.joins.items() if key in starts}
    assert len(joins) > 8
    # A shot cuts in at the middle of its fade, which this cut has a second of at most.
    assert all(-0.05 <= at - starts[key] <= 0.55 for key, at in joins.items())


def test_the_shots_of_a_group_are_on_screen_together(saved):
    params, attempt = saved
    _planned(params, Maker(wall(6, 7, 8, least=30, comfortable=30)))

    board = read_storyboard(attempt)

    shots = {row.asset_id: row for row in board.shots}
    together = [shots[f"chosen-{n}"] for n in (6, 7, 8)]
    assert {row.start for row in together} == {together[0].start}
    assert {row.seconds for row in together} == {18.0}
    assert [row.beside for row in together] == [False, True, True]
    # The next shot fades in over the group's last second.
    assert shots["chosen-9"].start == pytest.approx(together[0].start + 17.0)


def test_a_group_a_removed_shot_was_in_gives_no_time_to_the_edited_film(saved):
    params, attempt = saved
    _planned(params, Maker(wall(6, 7, 8, least=30, comfortable=30)))

    whole = film_storyboard(attempt, None)
    edited = film_storyboard(attempt, {"removed_asset_ids": ["chosen-7"]})

    assert whole is not None and edited is not None
    assert whole.film_seconds == read_storyboard(attempt).film_seconds
    assert not any(row.beside for row in edited.shots)
    assert max(row.seconds for row in edited.shots) == 4.0
