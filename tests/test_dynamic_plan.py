"""The dynamic plan: who may add to it, its seed, and its form on disk."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import read_only
from immich_memories.analysis.dynamic.saved import (
    DYNAMIC_PLAN_FILE,
    keep_dynamic_plan,
    read_dynamic_plan,
)
from immich_memories.analysis.dynamic.step import DynamicStep, film_seed
from immich_memories.analysis.dynamic.units import (
    DynamicPlan,
    Need,
    Picture,
    Unit,
    plan_from,
    plan_record,
)
from immich_memories.timeperiod import DateRange
from tests.test_dynamic_fit import cut_of, group, join


class Maker:
    """Proposes the units it was given; an exception among them is raised when reached."""

    extra_pictures = None

    def __init__(self, *units) -> None:
        self.proposed, self.cuts = units, []

    def units(self, cut):
        self.cuts.append(cut)
        for unit in self.proposed:
            if isinstance(unit, Exception):
                raise unit
            yield unit


WALL = group("p5", "p6", "p7", least=8, comfortable=10)


def film(**changes):
    span = DateRange(datetime(2030, 1, 1, tzinfo=UTC), datetime(2030, 12, 31, tzinfo=UTC))
    return SimpleNamespace(
        **({"product": "year_in_review", "date_ranges": (span,), "people": ("Robin",)} | changes)
    )


def test_without_makers_only_the_photo_lengths_change():
    cut = cut_of()
    plan = DynamicStep(7).plan(cut)

    assert replace(plan, lengths={}) == DynamicPlan((), 7, 0.6)
    assert sum(plan.lengths.values()) == pytest.approx(cut.seconds)


def test_the_plan_holds_the_units_with_their_length():
    plan = DynamicStep(7, (Maker(WALL),)).plan(cut_of())

    assert plan.units == (replace(WALL, beats=10.0),)
    assert plan.lengths.keys() == {f"p{n}" for n in range(20) if n not in {5, 6, 7}}
    assert sum(plan.lengths.values()) == pytest.approx(17 * 4.352)


def test_a_maker_s_smaller_layout_is_used_when_the_larger_does_not_fit(caplog):
    large = group("p5", "p6", "p7", "p8", extra=["x"], least=80, comfortable=90)

    refused = DynamicStep(7, (Maker(large, WALL),)).plan(cut_of(seconds=3.5))
    assert [unit.chosen for unit in refused.units] == [WALL.chosen]
    # The other way round, the second choice is simply not needed: nothing to say about it.
    first = DynamicStep(7, (Maker(WALL, large),)).plan(cut_of())
    assert [unit.chosen for unit in first.units] == [WALL.chosen]
    assert not caplog.records


def test_later_makers_see_what_is_taken():
    late = Maker()
    DynamicStep(7, (Maker(WALL), late)).plan(cut_of())

    [cut] = late.cuts
    assert cut.taken == {"p5", "p6", "p7"}
    assert (cut.seed, cut.beat_seconds) == (7, 0.6)


@pytest.mark.parametrize(
    "error", [ValueError("x"), RuntimeError("x"), KeyError("x"), RecursionError("x")]
)
def test_a_maker_that_fails_loses_its_own_units_only(caplog, error):
    other = group("p12", "p13", least=8, comfortable=10)
    broken = Maker(group("p2", "p3", least=8, comfortable=10), error)

    plan = DynamicStep(7, (Maker(WALL), broken, Maker(other))).plan(cut_of())

    assert [unit.chosen for unit in plan.units] == [WALL.chosen, other.chosen]
    assert len(caplog.records) == 1


def test_options_that_cannot_be_stored_cost_that_maker_only():
    odd = replace(group("p12", "p13", least=8, comfortable=10), options={"box": object()})

    plan = DynamicStep(7, (Maker(odd), Maker(WALL))).plan(cut_of())

    assert [unit.chosen for unit in plan.units] == [WALL.chosen]


def test_a_maker_may_hand_on_what_it_read_in_the_cut():
    facts = read_only({"faces": [{"box": [0, 0.5]}], "tags": {"b", "a"}})
    cut = cut_of(p5={"facts": facts})

    class Copies(Maker):
        def units(self, cut):
            read = cut.shots[5].facts
            pictures = [replace(row, options=read) for row in WALL.pictures]
            yield replace(WALL, options={"first": read}, pictures=tuple(pictures))

    [unit] = DynamicStep(7, (Copies(),)).plan(cut).units

    plain = {"faces": [{"box": [0, 0.5]}], "tags": ["a", "b"]}
    assert unit.options == {"first": plain}
    assert unit.pictures[0].options == plain


def test_a_later_group_takes_the_join_inside_it_and_says_so(caplog):
    joins = Maker(join("p5", "p6"), join("p7", "p8"), join("p11", "p12"))

    with caplog.at_level(logging.INFO):
        plan = DynamicStep(7, (joins, Maker(WALL))).plan(cut_of())

    assert [unit.chosen for unit in plan.units] == [WALL.chosen, ("p7", "p8"), ("p11", "p12")]
    assert [row.message for row in caplog.records] == [
        "1 joins gave way to a group with both their shots"
    ]


def test_the_same_cut_gets_the_same_plan():
    step = DynamicStep(7, (Maker(WALL),))

    assert plan_record(step.plan(cut_of())) == plan_record(step.plan(cut_of()))


def test_the_seed_reads_the_film_and_never_its_pictures():
    seed = film_seed(film())

    assert seed == film_seed(film(people=("Robin",), pictures=("a", "b")))
    assert film_seed(film(people=("A", "B"))) == film_seed(film(people=("B", "A")))
    assert len({seed, film_seed(film(product="trip")), film_seed(film(people=()))}) == 3


PLAN = DynamicPlan(
    units=(
        Unit(
            "group",
            (Picture("a", enters=0.0), Picture("x", "extra", 1.5, {"box": [0, 0, 1, 1]})),
            "wall",
            beats=9.0,
            needs=(Need(2, 8.0, 10.0), Need(1, 4.0, 5.0)),
            leaves=8.0,
            options={"camera": {"ease": "out"}},
        ),
        Unit("run", (Picture("y", "extra", taken_at="2024-02-01T12:00:00"),), "faces", at="ending"),
        Unit("run", (Picture("z", "extra"),), "faces", at="after", anchor="b"),
        Unit("shot", (Picture("b", starred=True),), "zoom", seconds=3.5, speed=0.5),
        Unit("join", (Picture("b"), Picture("c")), "swipe"),
    ),
    seed=7,
    beat_seconds=0.6,
    lengths={"d": 4.5},
)


def sealed(record):
    """A record with its digest made again, as a later version would write it."""
    from immich_memories.analysis.dynamic.units import _digest

    return record | {"sha256": _digest(record)}


def test_a_stored_plan_comes_back_whole():
    assert plan_from(json.loads(json.dumps(plan_record(PLAN)))) == PLAN


def test_a_later_version_s_keys_and_unreadable_units_leave_the_others():
    record = json.loads(json.dumps(plan_record(PLAN)))
    record["mood"] = "calm"
    record["units"][0]["depth"] = 3
    record["units"].insert(1, {"kind": "hologram", "frames": 12})
    record["units"].append("later")

    assert plan_from(sealed(record)) == PLAN


@pytest.mark.parametrize(
    "damage",
    [
        lambda record: record | {"seed": 8},
        lambda record: record | {"format": "dynamic-plan-v2"},
        lambda record: sealed({key: record[key] for key in record if key != "units"}),
        lambda record: sealed(record | {"lengths": [1]}),
        lambda record: [record],
    ],
)
def test_a_plan_changed_on_disk_is_refused(damage):
    with pytest.raises(ValueError, match="dynamic plan"):
        plan_from(damage(json.loads(json.dumps(plan_record(PLAN)))))


def test_the_plan_is_kept_private_beside_the_cut(tmp_path):
    assert read_dynamic_plan(tmp_path) is None

    keep_dynamic_plan(lambda: DynamicStep(7, (Maker(WALL),)), cut_of, tmp_path)

    assert (tmp_path / DYNAMIC_PLAN_FILE).stat().st_mode & 0o777 == 0o600
    assert [unit.chosen for unit in read_dynamic_plan(tmp_path).units] == [WALL.chosen]


def fails():
    raise RuntimeError("late")


@pytest.mark.parametrize(
    ("step", "cut"), [(fails, cut_of), (lambda: DynamicStep(7), fails), (lambda: object(), cut_of)]
)
def test_a_failure_anywhere_keeps_no_plan_and_says_so_once(tmp_path, caplog, step, cut):
    keep_dynamic_plan(step, cut, tmp_path)

    assert not (tmp_path / DYNAMIC_PLAN_FILE).exists()
    assert len(caplog.records) == 1


def test_a_plan_keeps_how_much_longer_its_film_may_get_and_an_older_one_has_no_such_limit():
    asked, older = DynamicPlan((), 1, 0.6, may_grow=0.0), DynamicPlan((), 1, 0.6)

    assert plan_from(plan_record(asked)) == asked
    assert "may_grow" not in plan_record(older)
    assert plan_from(plan_record(older)) == older


@pytest.mark.parametrize(
    ("chosen_by_the_app", "seconds", "may_grow"),
    [(True, 60.0, 540.0), (True, 600.0, 0.0), (True, 900.0, 0.0), (False, 60.0, 0.0)],
)
def test_only_a_length_the_app_chose_may_grow_and_never_past_ten_minutes(
    chosen_by_the_app, seconds, may_grow
):
    film = FilmContext(
        Path(), "month", (), automatic_length=chosen_by_the_app, target_seconds=seconds
    )

    assert film.may_grow == may_grow


def test_an_old_plan_loads_without_its_title_motion_decision():
    record = sealed(plan_record(PLAN) | {"animated_title_background": False})
    plan = plan_from(record)
    assert plan == PLAN
    assert "animated_title_background" not in plan_record(plan)
