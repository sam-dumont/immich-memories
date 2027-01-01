"""Title cards count towards the finished film's length."""

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.config import Config


def test_finished_seconds_count_each_borrowed_part_only_once():
    from immich_memories.analysis.dynamic.title_motion import title_length

    config = Config.model_validate({"effects": {"level": "auto"}})
    shots = (CutShot("a", 3), CutShot("b", 3, card="month"))
    cut = SettledCut(shots, longest_photo=4, title_seconds=2, divider_seconds=1, ending_seconds=2)
    assert title_length(config, cut) == 2 + 1 + 2 - 0.5 - 1
    config.title_screens.animated_background = False
    assert title_length(config, cut) == 2 + 1 + 2 - 0.5 - 1
    config.title_screens.enabled = False
    assert title_length(config, cut) == 0
