"""Two videos cut where somebody can walk on, each as long as it was and with whole sentences."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.analysis.dynamic.moved_windows import Shown, moved_windows
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.dynamic.units import JOIN, DynamicPlan, Picture, Unit
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import ready_for_its_joins
from immich_memories.processing.drawn_joins import CARRY_ON
from immich_memories.processing.join_carry_on import packed_outline
from tests.conftest import make_clip

REACH = (0.2, 0.8)


def _video(start=4.0, end=8.0, seconds=20.0, spoken=()):
    return Shown((start, end), seconds, spoken)


def test_both_keep_their_length_and_cut_where_they_meet():
    first, second = moved_windows(_video(), _video(end=9.0), (7.0, 5.5), REACH)

    assert first == (3.0, 7.0)
    assert second == (5.5, 10.5)


@pytest.mark.parametrize(
    ("before", "after", "met"),
    [
        (_video(1.0, 5.0), _video(), (3.5, 4.0)),
        (_video(seconds=8.5), _video(), (8.0, 4.0)),
        (_video(), _video(0.0, 4.0), (8.0, 0.1)),
        (_video(), _video(seconds=8.5), (8.0, 5.0)),
        (_video(spoken=[(6.0, 7.5)]), _video(), (7.0, 4.0)),
        (_video(spoken=[(2.5, 3.5)]), _video(), (7.0, 4.0)),
        (_video(), _video(spoken=[(8.5, 9.5)]), (8.0, 5.0)),
    ],
    ids=["no footage before", "no footage under the change", "it has not started yet",
         "no footage after", "it ends in a sentence", "it starts in one",
         "the next one ends in one"],
)  # fmt: skip
def test_a_video_that_would_lose_something_stays_as_it_is(before, after, met):
    assert moved_windows(before, after, met, REACH) is None


def test_the_moment_may_be_anywhere_in_the_video():
    first, second = moved_windows(_video(), _video(), (15.0, 13.0), REACH)

    assert (first, second) == ((11.0, 15.0), (13.0, 17.0))


def test_a_crowd_is_no_sentence():
    crowd = _video(spoken=[(0.0, 20.0)])

    assert moved_windows(crowd, _video(), (7.0, 4.0), REACH) is not None


# --- in the render ---------------------------------------------------------------------------

STILL = {
    "boxes": [[at, 0.4, 0.4, 0.6, 0.8] for at in (-30, 60)],
    "outlines": [[at, packed_outline(np.ones((32, 32)))] for at in (-30, 60)],
}


def _join(windows, **marks):
    options = {
        **{"before": STILL, "after": STILL, "zooms": [1, 1], "spot": [0.5, 0.6]},
        **{"windows": windows},
        **marks,
    }
    return Unit(JOIN, (Picture("first"), Picture("second")), effect=CARRY_ON, options=options)


def _params(tmp_path, *units, **segments):
    kept = keep_dynamic_plan(
        # WHY: the plan as a cut keeps it; which joins it has is what the finder's tests are for.
        lambda: SimpleNamespace(plan=lambda _cut: DynamicPlan(units, 0, 0.5)),
        lambda: None,
        tmp_path,
    )
    assert kept is not None
    clips = [make_clip(key, duration=20) for key in ("first", "second")]
    return GenerationParams(
        clips=clips,
        output_path=tmp_path / "film.mp4",
        config=Config(),
        editorial_attempt_dir=tmp_path,
        editorial_render_timing={},
        clip_segments={"first": (4.0, 8.0), "second": (4.0, 9.0)} | segments,
    )


@pytest.mark.usefixtures("effects_on")
def test_a_render_plays_the_videos_where_they_meet(tmp_path):
    params = _params(tmp_path, _join([[3.0, 7.0], [5.5, 10.5]]))

    moved = ready_for_its_joins(params)

    assert moved.clip_segments == {"first": (3.0, 7.0), "second": (5.5, 10.5)}
    # Under the change both videos go on: the first after the cut, the next one before it.
    assert moved.clip_spares["first"][1] > 1.5 and moved.clip_spares["second"][0] > 0.8
    assert ready_for_its_joins(moved) == moved
    assert params.clip_segments["first"] == (4.0, 8.0)


@pytest.mark.usefixtures("effects_on")
@pytest.mark.parametrize(
    ("unit", "changed"),
    [
        (_join([[3.0, 7.0], [5.5, 10.5]]), {"first": (4.0, 7.0)}),
        (_join([[3.0, 7.0]]), {}),
        (_join(None), {}),
    ],
    ids=["shorter since", "half a pair", "no windows"],
)
def test_a_join_that_does_not_fit_any_more_moves_nothing(tmp_path, unit, changed):
    params = _params(tmp_path, unit, **changed)

    assert ready_for_its_joins(params) == params


@pytest.mark.usefixtures("effects_on")
def test_what_a_live_photo_plays_is_never_moved(tmp_path):
    params = _params(tmp_path, _join([[3.0, 7.0], [5.5, 10.5]]))
    params.clips[1].editorial_live_manifest = {"selected_interval": [4.0, 9.0]}

    assert ready_for_its_joins(params) == params


def test_with_effects_off_every_video_plays_its_own_window(tmp_path):
    params = _params(tmp_path, _join([[3.0, 7.0], [5.5, 10.5]]))
    params.config.effects.enabled = False

    assert ready_for_its_joins(params) == params
