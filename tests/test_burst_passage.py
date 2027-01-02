"""A burst belongs to one photo of the cut and ends on it."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.dynamic.burst_passage import BurstPassage
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial


def _photo(key, minute, seconds=5, **changes):
    return CutShot(key, seconds, taken_at=datetime(2031, 1, 1, 12, minute), **changes)


def _frames(shot, count=4):
    return tuple(
        ExtraPicture(
            f"{shot.asset_id}-{n}",
            shot.taken_at - timedelta(seconds=count - n),
            "",
            0,
            shot.asset_id,
            "moment",
            "",
            False,
            1,
            "unknown",
        )
        for n in range(count)
    )


def _plan(shots, bursts, seed=3):
    step = DynamicStep(seed, (BurstPassage(),), GroupMaterial(bursts=bursts), may_grow=0)
    return step.plan(SettledCut(shots, longest_photo=7))


@pytest.mark.parametrize("count", [3, 4, 5])
def test_a_burst_fits_in_a_film_of_the_asked_length(count):
    shot = _photo("chosen", 1, 1.5)
    shots = (shot, _photo("next", 2))
    frames = _frames(shot, count)
    plan = _plan(shots, {"chosen": frames})
    (unit,) = plan.units
    assert unit.chosen == ("chosen",)
    assert unit.extra == tuple(frame.asset_id for frame in frames)
    assert unit.beats == pytest.approx(count / 6 + 2)
    assert unit.beats * plan.beat_seconds + plan.lengths.get("next", 5) <= 6.5


def test_no_burst_leaves_the_photo_alone():
    assert not _plan((_photo("still", 1),), {}).units


@pytest.mark.parametrize("blocked", ["taken", "card", "slot", "moving"])
def test_a_photo_already_in_use_stays_as_it_is(blocked):
    shot = _photo("photo", 1)
    changes = {"card": "divider", "slot": ("photo", "other"), "moving": True}
    material = GroupMaterial(bursts={"photo": _frames(shot)})
    if blocked != "taken":
        shot = replace(shot, **{blocked: changes[blocked]})
    taken = frozenset({"photo"}) if blocked == "taken" else frozenset()
    cut = SettledCut((shot,), longest_photo=7, material=material, taken=taken)
    assert not list(BurstPassage().units(cut))


@pytest.mark.parametrize(("star", "winner"), [(True, "short"), (False, "long")])
def test_bursts_five_seconds_apart_keep_the_star_then_the_larger_burst(star, winner):
    short, long = _photo("short", 1, favourite=star), _photo("long", 2)
    bursts = {"short": _frames(short, 3), "long": _frames(long, 5)}
    (unit,) = _plan((short, long, _photo("last", 3)), bursts).units
    assert unit.chosen == (winner,)


def test_another_burst_can_play_forty_seconds_later():
    first, last = _photo("first", 1, 2), _photo("last", 3, 2)
    bursts = {shot.asset_id: _frames(shot) for shot in (first, last)}
    shots = (first, _photo("clip", 2, 38, moving=True), last)
    assert {unit.key for unit in _plan(shots, bursts).units} == {"first", "last"}


def test_a_tie_goes_by_the_seed():
    shots = (_photo("first", 1, 2), _photo("second", 2, 2))
    bursts = {shot.asset_id: _frames(shot) for shot in shots}

    def winners():
        return [_plan(shots, bursts, seed).units[0].key for seed in range(10)]

    assert winners() == winners()
    assert set(winners()) == {"first", "second"}
