"""A film's groups get their time before its photos are shortened: selection leaves it free."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_reserve import seconds_for_groups
from immich_memories.analysis.dynamic.many_pictures import _due
from immich_memories.analysis.dynamic.units import DynamicPlan, plan_from, plan_record
from immich_memories.config.loader import Config
from immich_memories.processing.editorial_timing import (
    EditorialTimingPolicy,
    bind_editorial_timeline,
    build_editorial_timing_policy,
    read_editorial_timeline,
)
from tests.conftest import make_asset
from tests.test_dynamic_fit import BEAT, cut_of, fit, group

_SHORT = 2.85


def _short_cut(count: int, **changed) -> SettledCut:
    """Photos as short as they get in a lively film: none of them can give any time."""
    return replace(cut_of(count, seconds=_SHORT), shortest_photo=_SHORT, **changed)


@pytest.mark.parametrize("count", [7, 12, 18, 30, 40])
def test_what_is_left_free_is_enough_for_the_groups_at_any_length(count: int):
    """Two groups of eight seconds, with one photo of the film in each."""
    groups = [group("p2", least=13, comfortable=13), group("p5", least=13, comfortable=13)]
    whole = count * _SHORT
    free = seconds_for_groups(DynamicPlan(_settled(groups), 1, BEAT), whole, _SHORT)
    shots = int((whole - free) / _SHORT) + 1

    film = fit(_short_cut(max(6, shots), group_seconds=free), *groups)

    assert len(film.effects) == 2


def _settled(groups) -> tuple:
    return tuple(replace(unit, beats=13) for unit in groups)


def test_without_it_a_short_lively_film_loses_its_group():
    one = group("p2", least=13, comfortable=13)

    assert not fit(_short_cut(8), one).effects
    assert fit(_short_cut(8, group_seconds=3.2), one).effects


def test_a_film_without_groups_or_with_time_for_them_leaves_nothing_free():
    small = tuple(replace(unit, beats=7) for unit in [group("p2", least=7, comfortable=7)])

    assert seconds_for_groups(DynamicPlan((), 1, BEAT), 24.0, _SHORT) == 0.0
    assert seconds_for_groups(DynamicPlan(small, 1, BEAT), 60.0, _SHORT) == 0.0


def test_nothing_else_uses_the_time_of_the_groups():
    cut = replace(cut_of(10, allowed=50.0), group_seconds=4.0)

    assert cut.unused_seconds == pytest.approx(6.0)


def test_a_film_is_as_long_for_its_groups_as_it_was_before_time_was_left_for_them():
    """Selection fills less of the film; a group is due as early or late as in the whole of it."""
    for seed in range(30):
        whole = replace(cut_of(8, seconds=3.0), seed=seed)
        less = replace(cut_of(7, seconds=3.0), seed=seed, group_seconds=3.0)
        assert _due(less) == _due(whole)


def test_the_plan_remembers_it_for_the_render():
    plan = DynamicPlan((), 1, BEAT, photo_seconds=3.35, group_seconds=3.29)

    assert plan_from(json.loads(json.dumps(plan_record(plan)))) == plan
    assert "group_seconds" not in plan_record(replace(plan, group_seconds=0.0))


def _policy() -> EditorialTimingPolicy:
    return build_editorial_timing_policy(
        config=Config(), target_seconds=60.0, memory_type="year_in_review"
    )


def test_selection_gets_less_of_the_film_and_the_saved_timing_stays_the_same():
    """A render compares the saved timing with its own settings, which know nothing of groups."""
    usual, less = _policy(), replace(_policy(), kept_free=5.0)
    assets = {"a": make_asset("a")}
    shots = [{"asset_id": "a", "seconds": 4.0}]
    before, after = usual.resolve(shots, assets), less.resolve(shots, assets)

    assert less.selection_budget(assets) == pytest.approx(usual.selection_budget(assets) - 5.0)
    assert after.content_budget == pytest.approx(before.content_budget - 5.0)
    bound = bind_editorial_timeline(less, after, ["a"])
    assert bound == bind_editorial_timeline(usual, before, ["a"])
    assert read_editorial_timeline(bound).content_budget == pytest.approx(before.content_budget)


@pytest.mark.parametrize("seconds", [-1.0, float("inf"), float("nan")])
def test_a_time_that_is_no_time_is_refused(seconds: float):
    with pytest.raises(ValueError, match="finite and nonnegative"):
        replace(_policy(), kept_free=seconds)
