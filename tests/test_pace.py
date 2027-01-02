"""A film borrows time between photos, once every unit has had its share."""

from datetime import timedelta

import pytest

from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.step import DynamicStep
from tests.test_dynamic_fit import BEAT, asked_for, cut_of, day, group, total
from tests.test_dynamic_plan import Maker


def _holds(cut):
    plan = DynamicStep(7).plan(cut)
    return [plan.lengths.get(shot.asset_id, shot.seconds) for shot in cut.shots]


def test_five_photos_seconds_apart_pass_quickly_and_the_last_two_stay():
    close = {f"p{n}": {"taken_at": day(3) + timedelta(seconds=n)} for n in range(3, 8)}
    cut = cut_of(12, **close)

    holds = _holds(cut)

    assert max(holds[3:8]) < min(holds[:3] + holds[8:])
    assert min(holds[-2:]) > max(holds[:-2])
    assert min(holds) == cut.shortest_photo
    assert sum(holds) == pytest.approx(cut.seconds, abs=0.001)


def test_evenly_spaced_photos_only_slow_at_the_ends():
    cut = cut_of(12)
    first, *middle, last_two, last = _holds(cut)

    assert first == pytest.approx(1.1 * middle[0])
    assert last_two == last == pytest.approx(1.2 * middle[0])
    assert len(set(middle)) == 1
    assert sum(middle) + first + last_two + last == pytest.approx(cut.seconds, abs=0.001)


def test_a_second_star_in_a_row_leaves_a_rest():
    cut = cut_of(12, p4={"favourite": True}, p5={"favourite": True}, p8={"favourite": True})

    holds = _holds(cut)

    assert holds[6] == pytest.approx(holds[2] * 1.25)
    assert holds[9] == holds[2]


def test_the_film_leaves_motion_a_shared_screen_a_group_and_a_short_photo_alone():
    pair = ("p6", "p7")
    cut = cut_of(
        12,
        p1={"moving": True},
        p2={"moving": True, "can_stand": True},
        p3={"seconds": 3.5},
        p6={"slot": pair},
        p7={"slot": pair},
    )
    wall = group("p4", "p5", least=14, comfortable=14)

    plan = DynamicStep(7, (Maker(wall),)).plan(cut)

    assert len(plan.units) == 1
    assert not {f"p{n}" for n in range(1, 8)} & plan.lengths.keys()
    assert plan.lengths.get("p11", 4) > 4


def test_the_planned_length_is_still_the_length_after_fitting_the_group():
    cut = asked_for(cut_of(12))
    wall = group("p5", "p6", least=16, comfortable=16)
    before = fit_units(cut, [wall], BEAT)

    plan = DynamicStep(7, (Maker(wall),), may_grow=0).plan(cut)
    after = fit_units(cut, plan.units, BEAT, lengths=plan.lengths)

    assert after.effects == before.effects
    assert after.lengths == plan.lengths
    assert total(cut, after) == pytest.approx(total(cut, before), abs=0.001)
    assert after.lengths.get("p0", 4) > 4
