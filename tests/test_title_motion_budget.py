"""Automatic CPU title motion uses the same time allowance as the other effects."""

from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.config import Config


def test_only_the_opening_and_dividers_in_the_cut_take_extra_title_time():
    from immich_memories.analysis.dynamic.title_motion import title_estimate

    config = Config.model_validate({"effects": {"level": "auto"}})
    shots = (CutShot("a", 3), CutShot("b", 3, card="month"), CutShot("c", 3))
    cut = SettledCut(shots, longest_photo=4)
    assert title_estimate(config, cut) == pytest.approx(9.30 + 3.18)

    shortened = replace(cut, title_seconds=1.75, divider_seconds=1)
    assert title_estimate(config, shortened) == pytest.approx((9.30 + 3.18) / 2)
    assert title_estimate(config, replace(cut, title_seconds=0, divider_seconds=0)) is None
    config.title_screens.animated_background = False
    assert title_estimate(config, cut) is None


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
