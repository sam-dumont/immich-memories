"""The film's count of its effects, and which shot gets which."""

import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.planned import Offer, PlannedEffects
from immich_memories.analysis.dynamic.shot_effects import ShotEffects
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import (
    JOIN,
    PASSAGE,
    RUN,
    SHOT,
    Need,
    Picture,
    Unit,
)

NAMES = [f"s{n}" for n in range(12)]
SHOTS = tuple(CutShot(name, 4.0) for name in NAMES)


def _on(name, effect):
    return Unit(SHOT, (Picture(name),), effect=effect, seconds=4.0)


def _join(before, after, effect="whip"):
    return Unit(JOIN, (Picture(before), Picture(after)), effect=effect)


class Kind:
    """One effect that works on these shots, with these weights."""

    def __init__(self, effect, **weights):
        self.effect, self.weights = effect, weights

    def offers(self, _cut):
        return [Offer(_on(name, self.effect), weight) for name, weight in self.weights.items()]


def _chosen(*kinds, seed=1, planned=(), taken=()):
    cut = SettledCut(
        SHOTS, 5.0, seed=seed, planned=PlannedEffects.of(NAMES, planned), taken=frozenset(taken)
    )
    return {unit.key: unit.effect for unit in ShotEffects(kinds).units(cut)}


def _everywhere(effect):
    return Kind(effect, **dict.fromkeys(NAMES, 1.0))


def test_the_count_says_what_the_film_shows_and_where():
    faces = Unit(RUN, (Picture("x", "extra"),), needs=(Need(1, 4, 8),), at="after", anchor="s6")
    planned = PlannedEffects.of(NAMES, [_on("s4", "ramp"), faces, _join("s1", "s2")])

    assert [(row.effect, row.first, row.last) for row in planned.rows] == [
        ("whip", 1, 2),
        ("ramp", 4, 4),
        ("run", 6.5, 6.5),
    ]
    assert planned.count("ramp") == 1


@pytest.mark.parametrize(
    ("beside", "at"),
    [(("s4", "s5"), 4.5), ((None, "s0"), -0.5), (("s11", None), 11.5)],
)
def test_a_map_counts_between_the_two_shots_it_stands_between(beside, at):
    a_map = Unit(PASSAGE, (), "route-tilted", needs=(Need(0, 4, 8),), beside=beside)
    [row] = PlannedEffects.of(NAMES, [a_map]).rows

    assert (row.effect, row.first, row.last) == ("route-tilted", at, at)


@pytest.mark.parametrize(
    ("name", "repeats"), [("s3", True), ("s0", False), ("s6", True), ("s9", False)]
)
def test_only_the_effect_right_beside_another_counts_as_a_repeat(name, repeats):
    planned = PlannedEffects.of(NAMES, [_join("s1", "s2"), _on("s5", "ramp"), _join("s7", "s8")])

    assert planned.repeats(_on(name, "ramp")) is repeats


def test_the_film_never_shows_one_effect_twice_in_a_row():
    for seed in range(20):
        effects = _chosen(_everywhere("ramp"), _everywhere("depth"), seed=seed)
        shown = [effects[name] for name in NAMES if name in effects]

        assert set(shown) == {"ramp", "depth"}
        assert all(one != other for one, other in zip(shown, shown[1:], strict=False))


def test_what_other_makers_planned_counts_too():
    ramps = Kind("ramp", s3=1.0, s9=1.0)

    assert len(_chosen(ramps)) == 1
    assert len(_chosen(ramps, planned=[_join("s5", "s6")])) == 2
    assert _chosen(ramps, planned=[_on("s6", "ramp")]) == {}


def test_a_plain_shot_stands_between_two_effects():
    ramps = Kind("ramp", s3=1.0)

    assert _chosen(ramps, planned=[_on("s4", "depth")]) == {}
    assert _chosen(ramps, planned=[_join("s4", "s5")]) == {}
    assert _chosen(ramps, planned=[_on("s5", "depth")]) == {"s3": "ramp"}
    for seed in range(20):
        places = sorted(
            NAMES.index(name)
            for name in _chosen(_everywhere("ramp"), _everywhere("depth"), seed=seed)
        )
        assert all(later - one > 1 for one, later in zip(places, places[1:], strict=False))


def test_a_shot_somebody_took_stays_theirs():
    assert _chosen(Kind("ramp", s3=1.0), taken=["s3"]) == {}


def test_a_kind_that_fits_one_shot_gets_it_as_often_as_one_that_fits_them_all():
    won = [
        _chosen(Kind("live", s5=1.0), _everywhere("depth"), seed=seed).get("s5") == "live"
        for seed in range(200)
    ]

    assert sum(won) > 150


def test_the_heavier_offer_is_chosen_more_often_but_not_always():
    ramps = Kind("ramp", s3=4.0, s9=1.0)
    chosen = [next(iter(_chosen(ramps, seed=seed))) for seed in range(200)]

    assert 130 < chosen.count("s3") < 190


def test_the_same_film_chooses_the_same_and_another_seed_something_else():
    kinds = _everywhere("ramp"), _everywhere("depth")

    assert _chosen(*kinds, seed=3) == _chosen(*reversed(kinds), seed=3)
    assert len({tuple(_chosen(*kinds, seed=seed).items()) for seed in range(10)}) > 5


def test_each_maker_sees_what_those_before_it_planned():
    seen = []

    class Maker:
        switch = None
        extra_pictures = None

        def __init__(self, *units):
            self.made = units

        def units(self, cut):
            seen.append([row.effect for row in cut.planned.rows])
            return self.made

    DynamicStep(1, (Maker(_on("s4", "ramp")), Maker(_join("s1", "s2")), Maker())).plan(
        SettledCut(SHOTS, 5.0)
    )

    assert seen == [[], ["ramp"], ["whip", "ramp"]]
