"""What a whole film can afford over a plain cut of the same length."""

from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.config.loader import Config
from immich_memories.processing import memory_budget
from tests.test_dynamic_fit import cut_of, group, join, shot, shown
from tests.test_dynamic_plan import Maker


def _plan(monkeypatch, path, cut, *candidates, cpus=2, level="auto", canvas=(1920, 1080)):
    # WHY: the container limit follows the test runner otherwise.
    monkeypatch.setattr(memory_budget, "available_cpus", lambda: cpus)
    # WHY: supply the proposals from a measured film without reading its source files.
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(*candidates),))
    config = Config(
        effects={"level": level}, hardware={"enabled": False}, title_screens={"enabled": False}
    )
    planner = production_step(config, FilmContext(path, "year_in_review", (), canvas=canvas))
    plan = planner.plan(cut)
    fitted = fit_units(cut, plan.units, plan.beat_seconds, lengths=plan.lengths)
    assert shown(fitted) == [row.asset_id for row in cut.shots]
    return {unit.effect for unit in plan.units}


def test_the_same_minute_of_film_with_two_or_eighteen_processors(tmp_path, monkeypatch):
    # Added 64.36 s on two cores and 5.39 s on eighteen over equal-length controls.
    durations = [2, 2, 4, 4, 4, 2, 4, 2, 4, 3.3, 3.3, 2, 2, 4, 4, 4, 2, 2, 4, 2]
    cut = cut_of(allowed=60.6, **{f"p{i}": {"seconds": d} for i, d in enumerate(durations)})
    beats = 6.6 / PLANNED_BEAT_SECONDS
    choices = (
        replace(group("p9", "p10", least=beats, comfortable=beats), effect="quick_stills"),
        replace(join("p3", "p4"), effect="punch"),
        replace(join("p14", "p15"), effect="colour"),
        replace(shot("p6"), effect="speed-ramp"),
    )
    assert cut.seconds == pytest.approx(60.6)
    assert _plan(monkeypatch, tmp_path, cut, *choices) == {"quick_stills", "punch", "colour"}
    assert _plan(monkeypatch, tmp_path, cut, *choices, cpus=18) == {
        "quick_stills",
        "punch",
        "colour",
        "speed-ramp",
    }


def test_motion_on_title_cards_takes_its_share_and_stays_still_with_too_little_time(
    tmp_path, monkeypatch
):
    # WHY: reproduce the processor allocation of the control render.
    monkeypatch.setattr(memory_budget, "available_cpus", lambda: 2)
    # WHY: offer just one effect, identical across these cuts.
    candidate = replace(shot("p1"), effect="speed-ramp")
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(candidate),))
    config = Config(
        effects={"level": "auto"},
        hardware={"enabled": False},
        title_screens={"enabled": True, "animated_background": True},
    )
    planner = production_step(config, FilmContext(tmp_path, "year_in_review", ()))
    cut = replace(cut_of(count=8), title_seconds=3.5, ending_seconds=0.0)
    # 32 s plus a title can pay for either a 9.3 s moving title or a 28.19 s ramp.
    plan = planner.plan(cut)
    assert plan.animated_title_background is True
    assert not plan.units
    short = planner.plan(replace(cut, shots=cut.shots[:1]))
    assert short.animated_title_background is False
    plain = planner.plan(replace(cut, title_seconds=0))
    assert plain.animated_title_background is None
    assert [unit.effect for unit in plain.units] == ["speed-ramp"]


def test_a_fast_processor_without_a_graphics_chip_can_afford_an_expensive_join(
    tmp_path, monkeypatch
):
    cut = cut_of(count=6)
    turn = replace(join("p2", "p3"), effect="opening")
    assert _plan(monkeypatch, tmp_path, cut, turn, cpus=18) == {"opening"}
    assert _plan(monkeypatch, tmp_path, cut, turn) == set()
    assert _plan(monkeypatch, tmp_path, cut, turn, level="heavy") == {"opening"}
    assert _plan(monkeypatch, tmp_path, cut, turn, cpus=18, level="medium") == set()


def test_a_lighter_layout_can_still_take_the_same_shots(tmp_path, monkeypatch):
    # 6.6 s of carousel cost nearly 29 s. A mosaic of that length takes under 17.
    cut = cut_of(count=6)
    group_of_two = group("p2", "p3", least=11, comfortable=11)
    first, second = [replace(group_of_two, effect=name) for name in ("carousel", "mosaic")]
    assert _plan(monkeypatch, tmp_path, cut, first, second) == {"mosaic"}
    assert _plan(monkeypatch, tmp_path, cut, first, second, cpus=18) == {"carousel"}


def test_a_larger_picture_costs_more_and_an_affordable_join_after_a_refusal_still_plays(
    tmp_path, monkeypatch
):
    cut = cut_of(count=6)
    inset = replace(join("p1", "p2"), effect="inset")
    whip = replace(join("p3", "p4"), effect="whip")
    assert _plan(monkeypatch, tmp_path, cut, inset, whip) == {"inset", "whip"}
    assert _plan(monkeypatch, tmp_path, cut, inset, whip, canvas=(2160, 3840)) == {"whip"}


def test_a_render_worker_does_not_inherit_the_requesters_cpu_limit(tmp_path, monkeypatch):
    from tests.render_workers import with_worker

    # WHY: a remote worker answers with its own supported drawings.
    config = Config(effects={"level": "auto"})
    with_worker(config, ["speed-ramp"])
    ramp = replace(shot("p3"), effect="speed-ramp")
    # WHY: the cut has no real video file to read.
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(ramp),))
    planner = production_step(config, FilmContext(tmp_path, "day", ()))
    assert [unit.effect for unit in planner.plan(cut_of(count=5)).units] == ["speed-ramp"]


def test_a_passing_effects_check_describes_the_clock_allowance():
    from immich_memories.preflight_effects import check_effects

    config = Config(effects={"level": "auto"}, hardware={"enabled": False})
    assert "extra minute per minute" in check_effects(config).message


def test_each_available_effect_has_a_matched_control():
    from immich_memories.analysis.dynamic.cost import LEVELS
    from immich_memories.analysis.dynamic.render_budget import EXTRA_SECONDS

    assert set(LEVELS) == set(EXTRA_SECONDS)


def test_a_map_that_returns_is_budgeted_in_one_go():
    from immich_memories.analysis.dynamic.render_budget import RenderBudget
    from tests.test_route_passages import journey

    _, cut, pieces = journey(others=8)
    assert len(pieces) > 1
    small = RenderBudget(0.0, 2, 1.0, None)
    cut = replace(cut, may_grow=600.0)
    full = replace(small, seconds=1000.0).fit(cut, [], pieces)
    assert len(full.effects) == len(pieces)
    # Even granting the extra duration of the entire map, 4K CPU time runs over.
    refused = replace(small, pixels=4.0).fit(cut, [], pieces)
    assert not refused.effects
    assert {unit.beside for unit, _ in refused.refused} == {unit.beside for unit in pieces}
