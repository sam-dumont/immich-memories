"""Which part of its clip a playing shot shows."""

import pytest

from immich_memories.analysis.clips.shot_actions import ShotPart
from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.analysis.runtime.settled_cut import _part_of
from tests.conftest import make_asset

ASSETS = {"shot": make_asset("shot")}


@pytest.mark.parametrize(
    ("mode", "row", "ends", "part"),
    [
        ("motion", {}, 7.5, ShotPart(ASSETS["shot"], 2.5, 7.5)),
        ("motion", {"live_material": {"any": "clips"}}, 7.5, None),
        ("still", {}, 7.5, None),
        ("motion", {}, None, None),
    ],
    ids=["a video", "a burst of several clips", "a photo", "no known end"],
)
def test_a_video_shows_one_part_of_its_clip(mode, row, ends, part):
    shot = EditorialSelection("shot", start_time=2.5, end_time=ends, render_mode=mode)

    assert _part_of(row, shot, ASSETS) == part
