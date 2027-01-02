"""What a whole film can afford over a plain cut of the same length."""

from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.render_budget import RenderBudget, budget_for
from immich_memories.analysis.dynamic.step import DynamicStep, production_step
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial
from immich_memories.config.loader import Config
from immich_memories.processing import memory_budget
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from tests.test_dynamic_fit import cut_of, day, group, join, shot, shown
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


@pytest.mark.parametrize("gb", [3, 4, 16, None])
def test_auto_checks_memory_for_the_arch_but_keeps_the_wall(monkeypatch, gb):
    # WHY: control the container's reported memory, including an unknown limit.
    memory = memory_budget.MemoryBudget(gb * 2**30, "container limit") if gb else None
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: memory)
    cut = cut_of(count=40)
    arch = replace(join("p1", "p2"), effect="opening")
    wall = group("p4", "p5", least=11, comfortable=11)
    budget = budget_for(Config(effects={"level": "auto"}), (1920, 1080), cut)
    film = budget.fit(cut, [], [arch, wall])
    assert budget.fits(fit_units(cut, [arch], PLANNED_BEAT_SECONDS)) is (gb != 3)
    if gb == 3:
        assert film.refused == ((arch, "Not enough memory on this machine"),)
        assert [row.unit.effect for row in film.effects] == ["wall"]
    else:
        assert [row.unit.effect for row in film.effects] == ["opening", "wall"]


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
    # Both combinations fit a fifth of the respective warm generation estimates.
    assert _plan(monkeypatch, tmp_path, cut, *choices) == {
        "quick_stills",
        "punch",
        "colour",
        "speed-ramp",
    }
    assert _plan(monkeypatch, tmp_path, cut, *choices, cpus=18) == {
        "quick_stills",
        "punch",
        "colour",
        "speed-ramp",
    }


def test_the_opening_counts_towards_film_length_without_spending_effects_time(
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
    cut = replace(cut_of(count=5), title_seconds=3.5, ending_seconds=0.0)
    # A 28.19 s ramp fits with the title. The 20 s of shots alone allow under 28 s.
    assert [unit.effect for unit in planner.plan(cut).units] == ["speed-ramp"]
    assert not planner.plan(replace(cut, title_seconds=0)).units


def test_a_fast_processor_without_a_graphics_chip_can_afford_an_expensive_join(
    tmp_path, monkeypatch
):
    cut = cut_of(count=6)
    turn = replace(join("p2", "p3"), effect="opening")
    assert _plan(monkeypatch, tmp_path, cut, turn, cpus=18) == {"opening"}
    assert _plan(monkeypatch, tmp_path, cut, turn) == set()
    assert _plan(monkeypatch, tmp_path, cut, turn, level="heavy") == {"opening"}
    assert _plan(monkeypatch, tmp_path, cut, turn, cpus=18, level="medium") == {"opening"}
    assert _plan(monkeypatch, tmp_path, cut, turn, cpus=18, level="light") == set()


def test_a_lighter_layout_can_still_take_the_same_shots(tmp_path, monkeypatch):
    # 6.6 s of carousel cost nearly 29 s. A mosaic of that length takes under 17.
    cut = cut_of(count=5)
    group_of_two = group("p2", "p3", least=11, comfortable=11)
    first, second = [replace(group_of_two, effect=name) for name in ("carousel", "mosaic")]
    assert _plan(monkeypatch, tmp_path, cut, first, second) == {"mosaic"}
    assert _plan(monkeypatch, tmp_path, cut, first, second, cpus=18) == {"carousel"}


def test_a_larger_picture_costs_more_and_an_affordable_join_after_a_refusal_still_plays(
    tmp_path, monkeypatch
):
    cut = cut_of(count=5)
    inset = replace(join("p1", "p2"), effect="inset")
    whip = replace(join("p3", "p4"), effect="whip")
    assert _plan(monkeypatch, tmp_path, cut, inset, whip) == {"inset", "whip"}
    assert _plan(monkeypatch, tmp_path, cut, inset, whip, canvas=(2160, 3840)) == {"whip"}


@pytest.mark.parametrize(("cpus", "plain"), [(2, 420), (18, 48), (6, 141)])
def test_auto_spends_under_a_fifth_of_the_plain_generation_estimate(monkeypatch, cpus, plain):
    # WHY: each machine must get its own generation and effect costs.
    monkeypatch.setattr(memory_budget, "available_cpus", lambda: cpus)
    config = Config(effects={"level": "auto"}, title_screens={"enabled": False})
    cut = cut_of(count=15)
    budget = budget_for(config, (1920, 1080), cut)
    assert budget.seconds == pytest.approx(plain / 5)


def test_combined_cost_at_the_limit_is_refused_even_when_the_film_grows():
    cut = cut_of()
    wall = group("p4", "p5", least=15, comfortable=15)
    punch = replace(join("p1", "p2"), effect="punch")
    full = fit_units(cut, [wall, punch], PLANNED_BEAT_SECONDS)
    assert full.extra > 0
    budget = RenderBudget(25.84 * 9 / 6.6 + 5.41 + 7, 2, 1)
    assert budget.estimate(full).effects == pytest.approx(budget.seconds)
    assert not budget.fits(full)
    assert replace(budget, seconds=budget.seconds + 0.01).fits(full)


def _tight_plan(*makers, limit=30):
    extras = tuple(
        ExtraPicture(key, day(3), "", 3, "p3", "period", "", False, 1.0, "portrait")
        for key in ("x", "y", "z", "w", "v", "u")
    )
    cut = cut_of()
    budget = RenderBudget(limit, 2, 1)
    step = DynamicStep(7, makers, material=GroupMaterial(extras=extras), budget=lambda _: budget)
    plan = step.plan(cut)
    film = fit_units(cut, plan.units, plan.beat_seconds, lengths=plan.lengths)
    assert shown(film) == [row.asset_id for row in cut.shots]
    assert budget.fits(film)
    return [row.unit.extra or row.unit.effect for row in film.effects]


def test_when_tight_a_wall_beats_a_ramp_and_the_leftover_pays_for_a_join():
    ramp = replace(shot("p8"), effect="speed-ramp")
    wall = group("p3", "p4", least=11, comfortable=11, extra=("x", "y"))
    punch = replace(join("p11", "p12"), effect="punch")
    assert _tight_plan(Maker(ramp, punch, wall), limit=32) == [("x", "y"), "punch"]
    # Charge all 25.84 seconds for the wall, even with two new photos.
    assert _tight_plan(Maker(ramp, punch, wall), limit=30) == [("x", "y")]


def test_more_extra_pictures_per_second_wins_across_makers():
    # Three for 42 s lose to two for 14 s. Even a wall showing four chosen shots
    # has no new ones, and the picture outside the vetted material cannot compete.
    low = group("p2", "p3", least=15, comfortable=15, extra=("x", "y", "z"))
    high = group("p6", least=6, comfortable=6, extra=("w", "v"))
    repeat = group("p9", "p10", "p11", "p12", least=13, comfortable=13)
    refused = group("p15", least=6, comfortable=6, extra=("x", "y", "z", "missing"))
    makers = (Maker(low, repeat), Maker(refused, high))
    assert _tight_plan(*makers, limit=42.5) == [("w", "v")]
    assert _tight_plan(*makers, limit=100) == [("x", "y", "z"), ("w", "v"), "wall"]


def test_equal_yield_keeps_the_seeded_preference_and_never_uses_an_extra_twice():
    later = group("p9", "p10", least=11, comfortable=11, extra=("x", "y"))
    earlier = group("p3", "p4", least=11, comfortable=11, extra=("z", "w"))
    repeated = group("p12", "p13", least=11, comfortable=11, extra=("y", "v"))
    assert _tight_plan(Maker(later), Maker(earlier)) == [("x", "y")]
    assert _tight_plan(Maker(earlier), Maker(later)) == [("z", "w")]
    assert _tight_plan(Maker(later, repeated), limit=80) == [("x", "y")]


def test_extra_video_clips_take_priority_over_an_earlier_ramp():
    from immich_memories.analysis.dynamic.action_chain import ActionChain
    from immich_memories.analysis.structure.group_material import ExtraVideo

    cut = cut_of()
    clips = tuple(ExtraVideo(key, day(4), 0, 3, 1, True, 5, "p4", False) for key in ("a", "b", "c"))
    material = GroupMaterial(videos=clips)
    ramp = Maker(replace(shot("p8"), effect="speed-ramp"))
    budget = RenderBudget(30, 2, 1)
    step = DynamicStep(
        7, (ramp, ActionChain()), material=material, may_grow=0, budget=lambda _: budget
    )
    [unit] = step.plan(cut).units
    assert set(unit.extra) == {"a", "b", "c"}


def test_a_render_worker_does_not_inherit_the_requesters_cpu_limit(tmp_path, monkeypatch):
    from tests.render_workers import with_worker

    # WHY: a remote worker answers with its own supported drawings.
    config = Config(effects={"level": "auto"}, title_screens={"enabled": False})
    with_worker(config, ["speed-ramp"])
    ramp = replace(shot("p3"), effect="speed-ramp")
    # WHY: the cut has no real video file to read.
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(ramp),))
    planner = production_step(config, FilmContext(tmp_path, "day", ()))
    assert not planner.plan(cut_of(count=5)).units
    assert [unit.effect for unit in planner.plan(cut_of(count=6)).units] == ["speed-ramp"]
    # WHY: even a tiny client cannot stop a worker drawing an affordable arch.
    monkeypatch.setattr(memory_budget, "available_cpus", lambda: pytest.fail("local CPU"))
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: pytest.fail("local memory"))
    worker = budget_for(config, None, cut_of(count=15))
    assert worker.fits(fit_units(cut_of(), [replace(join("p1", "p2"), effect="opening")], 0.6))


def test_auto_only_spends_on_effects_the_worker_draws(tmp_path, monkeypatch):
    from tests.render_workers import with_worker

    config = Config(effects={"level": "auto"}, title_screens={"enabled": False})
    with_worker(config, ["punch"])
    ramp = replace(shot("p1"), effect="speed-ramp")
    punch = replace(join("p3", "p4"), effect="punch")
    # WHY: a ramp requires real video, but the worker's feature list rules it out.
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(ramp, punch),))
    planner = production_step(config, FilmContext(tmp_path, "day", ()))
    assert [unit.effect for unit in planner.plan(cut_of(count=6)).units] == ["punch"]


def test_worker_groups_do_not_borrow_the_requesters_memory(tmp_path, monkeypatch):
    from immich_memories.analysis.dynamic.many_pictures import ManyPictures
    from tests.render_workers import with_worker

    config = Config(effects={"level": "auto"})
    with_worker(config, ["wall"])
    # WHY: simulate a client too small to draw a group itself.
    monkeypatch.setattr(
        "immich_memories.analysis.dynamic.many_pictures.memory_budget",
        lambda: memory_budget.MemoryBudget(2**30, "container limit"),
    )
    planner = production_step(config, FilmContext(tmp_path, "day", (), canvas=(1920, 1080)))
    assert any(isinstance(maker, ManyPictures) for maker in planner.makers)


@pytest.mark.parametrize("gb", [3, 16, None])
def test_a_passing_effects_check_describes_the_clock_allowance(monkeypatch, gb):
    from immich_memories.preflight_effects import check_effects

    # WHY: simulate different physical and container limits.
    memory = memory_budget.MemoryBudget(gb * 2**30, "container limit") if gb else None
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: memory)
    config = Config(effects={"level": "auto"}, hardware={"enabled": False})
    result = check_effects(config)
    assert "under 20%" in result.message and "estimated" in result.message
    assert "maps" in result.message
    assert ("4 GB" in result.message) is (gb == 3)
    assert "graphics chip" not in result.message
    assert result.details is None


def test_preflight_names_the_worker_estimate_without_printing_settings():
    from immich_memories.preflight_effects import check_effects
    from tests.render_workers import with_worker

    config = Config(
        effects={"level": "auto"},
        render={"worker_base_url": "https://worker.example/render", "worker_token": "private-key"},
    )
    with_worker(config, ["punch"])
    result = check_effects(config)
    assert "under 20%" in result.message and "two-core" in result.message
    assert "worker.example" not in str(result) and "private-key" not in str(result)


def test_classic_is_the_default_and_preflight_names_it():
    from immich_memories.preflight_effects import check_effects

    config = Config()
    assert config.effects.level == "off"
    assert "Classic" in check_effects(config).message


@pytest.mark.parametrize(("view", "cost"), [(ROUTE_ABOVE, 13.27), (ROUTE_TILTED, 17.97)])
def test_a_map_that_returns_counts_every_piece_outside_the_allowance(view, cost):
    from tests.test_route_passages import journey

    _, cut, pieces = journey(others=8)
    assert len(pieces) > 1
    pieces = [replace(unit, effect=view) for unit in pieces]
    small = RenderBudget(0.0, 2, 4.0)
    cut = replace(cut, may_grow=600.0)
    full = small.fit(cut, [], pieces)
    assert len(full.effects) == len(pieces)
    assert small.fits(full)
    assert small.estimate(full).maps == pytest.approx(
        4 * cost * sum(row.seconds for row in full.effects) / 15 + 7 * full.extra
    )
    assert full.extra > 0
    punch = replace(join("other-1", "other-2"), effect="punch")
    for limit, allowed in ((21, False), (22, True)):
        budget = replace(small, seconds=limit)
        for kept in ([], pieces):
            film = budget.fit(cut, kept, [punch])
            assert (punch in [row.unit for row in film.effects]) is allowed
            assert shown(film) == [shot.asset_id for shot in cut.shots]
    if view == ROUTE_TILTED:
        refused = replace(small, memory=3 * 2**30).fit(cut, [], pieces)
        assert not refused.effects
        assert refused.refused == tuple((u, "Not enough memory on this machine") for u in pieces)


def test_a_map_cannot_hide_the_extra_second_of_a_ramp():
    from tests.test_route_passages import journey

    _, cut, pieces = journey(others=8)
    cut = replace(cut, may_grow=600.0)
    ramp = replace(shot("other-1"), effect="speed-ramp", seconds=5, speed=0.8)
    budget = RenderBudget(30, 2, 1)
    both = fit_units(cut, [*pieces, ramp], PLANNED_BEAT_SECONDS)
    assert budget.estimate(both, cut).effects == pytest.approx(28.19 + 7)
    assert not budget.fits(both, cut)
    assert not budget.fits(both)
    assert len(budget.fit(cut, pieces, [ramp]).effects) == len(pieces)
