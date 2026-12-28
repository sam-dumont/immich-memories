"""What looks for somebody walking through a film's videos, and what plays of each video."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.analysis.runtime.settled_cut import _video
from immich_memories.analysis.runtime.walk_eyes import WalkEyes
from immich_memories.api.models import Person
from tests.conftest import make_asset


def _opened(path, caplog):
    with caplog.at_level(logging.INFO):
        eyes = WalkEyes.open(path)
    return eyes, [r.message for r in caplog.records if r.message.startswith("Nobody walks on")]


def test_without_the_model_one_line_says_how_to_get_it(tmp_path, caplog):
    eyes, said = _opened(tmp_path / "gone.onnx", caplog)

    assert eyes is None
    assert len(said) == 1 and "isn't installed (`models fetch` gets it)" in said[0]


def test_another_file_in_its_place_is_not_used(tmp_path, caplog):
    path = tmp_path / "other.onnx"
    path.write_bytes(b"not the model")

    eyes, said = _opened(path, caplog)

    assert eyes is None
    assert len(said) == 1 and "can't be used (RuntimeError)" in said[0]


def _shot(**changes):
    return EditorialSelection(
        "walk", **{"start_time": 2.0, "end_time": 6.0, "render_mode": "motion"} | changes
    )


def test_a_video_comes_with_its_window_its_speech_and_who_it_is():
    row = {"speech_regions": [[1, 2.5]]}

    walk = make_asset("walk")
    walk.people = [Person(id="kit", birthDate=walk.local_taken_at - timedelta(days=900))]

    video = _video(walk, row, _shot(), lambda _asset: "A child walks")

    assert video is not None
    assert (video.window, video.seconds, video.spoken) == ((2.0, 6.0), 10.0, ((1.0, 2.5),))
    assert video.person is not None and video.person.id == "kit"


@pytest.mark.parametrize(
    ("row", "changes"),
    [
        ({}, {"render_mode": "still"}),
        ({"live_material": True}, {}),
        ({}, {"start_time": None}),
    ],
    ids=["shown as a photo", "a Live Photo's clip", "no window"],
)
def test_a_shot_that_plays_no_video_of_its_own_has_none(row, changes):
    assert _video(make_asset("walk"), row, _shot(**changes), lambda _asset: "") is None
