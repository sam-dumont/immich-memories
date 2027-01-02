"""What a machine can draw is settled before the film is planned, never at its render."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic import cost, step
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import (
    EXTRA_SECONDS,
    LEVELS,
    Level,
    allowed,
    ceiling,
    has_graphics_chip,
    level_of,
)
from immich_memories.analysis.dynamic.route_passages import RoutePassages
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan, read_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep, production_step
from immich_memories.config import tiers
from immich_memories.config.loader import Config
from immich_memories.config.unsupported import every_warning_said_again
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import usable_plan
from immich_memories.generate_film_effects import FilmEffects
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_effects import check_effects
from immich_memories.processing import hardware, memory_budget
from immich_memories.processing.drawn_joins import CARRY_ON, OPENING
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import CAROUSEL, ONE_PERSON, WALL
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.titles import gpu_work
from tests.render_workers import with_worker
from tests.test_dynamic_fit import cut_of, group, join
from tests.test_dynamic_plan import Maker
from tests.test_route_passages import SHARES, film_of, outing

pytestmark = pytest.mark.usefixtures("effects_on")

LIGHT = replace(group("p5", "p6", least=8, comfortable=10), effect="light")
LARGE = replace(group("p5", "p6", least=8, comfortable=10), effect="large")
HEAVY = replace(group("p5", "p6", "p7", least=8, comfortable=10), effect="heavy")


@pytest.fixture(autouse=True)
def costs(monkeypatch):
    monkeypatch.setattr(
        cost,
        "LEVELS",
        {
            **cost.LEVELS,
            "light": (Level.LIGHT, Level.LIGHT),
            "heavy": (Level.HEAVY, Level.HEAVY),
            "large": (Level.MEDIUM, Level.HEAVY),
        },
    )


@pytest.fixture
def found(monkeypatch):
    """What the machine's probe answers; it runs FFmpeg on real devices otherwise."""

    def answer(backend: HWAccelBackend) -> None:
        monkeypatch.setattr(
            hardware, "detect_hardware_acceleration", lambda _pin: HWAccelCapabilities(backend)
        )

    return answer


def test_a_wall_is_light_at_full_hd():
    assert level_of(WALL) is Level.LIGHT


@pytest.mark.parametrize("effect", LEVELS)
def test_levels_follow_the_extra_seconds_on_two_cores(effect):
    seconds, _, _ = EXTRA_SECONDS[effect]
    if effect == ROUTE_TILTED:
        hd = Level.HEAVY
    elif seconds > 30 or effect in {FACE_RUN, ONE_PERSON, CARRY_ON}:
        hd = Level.MEDIUM
    else:
        hd = Level.LIGHT
    assert level_of(effect) is hd
    assert level_of(effect, in_4k=True) is (Level.HEAVY if seconds > 15 else hd)


def test_no_effect_gets_cheaper_in_4k():
    for effect in LEVELS:
        assert level_of(effect, in_4k=True) >= level_of(effect)


def test_a_saved_medium_plan_keeps_every_effect_it_holds(tmp_path):
    medium = Config(effects={"level": "medium"}).effects
    units = (
        group("p2", "p3", least=8, comfortable=10),
        replace(group("p5", "p6", least=8, comfortable=10), effect=CAROUSEL),
        replace(join("p8", "p9"), effect=OPENING),
    )
    keep_dynamic_plan(
        lambda: DynamicStep(7, (Maker(*units),), ceiling=lambda: Level.MEDIUM), cut_of, tmp_path
    )
    saved = read_dynamic_plan(tmp_path)
    assert {unit.effect for unit in saved.units} == {WALL, CAROUSEL, OPENING}
    assert all(allowed(medium, unit.effect) for unit in saved.units)


@pytest.fixture
def saved_map(tmp_path):
    maker = RoutePassages([outing(8.5, SHARES)], _film(tmp_path))
    saved = keep_dynamic_plan(lambda: DynamicStep(7, (maker,)), film_of, tmp_path)
    assert {unit.effect for unit in saved.units} == {ROUTE_TILTED}
    return saved


def _render(tmp_path, config):
    return GenerationParams(
        clips=[],
        config=config,
        output_path=tmp_path / "film.mp4",
        editorial_attempt_dir=tmp_path,
        editorial_render_timing={"policy": {}},
    )


@pytest.mark.parametrize("level", ["auto", "heavy"])
@pytest.mark.parametrize(
    ("enabled", "backend", "kernels", "expected"),
    [
        (False, HWAccelBackend.APPLE, True, ROUTE_ABOVE),
        (True, HWAccelBackend.NONE, True, ROUTE_ABOVE),
        (True, HWAccelBackend.APPLE, False, ROUTE_ABOVE),
        (True, HWAccelBackend.APPLE, True, ROUTE_TILTED),
    ],
)
def test_a_tilted_map_needs_a_working_gpu_even_for_a_saved_cut(
    tmp_path, monkeypatch, found, saved_map, level, enabled, backend, kernels, expected
):
    # WHY: use one recorded outing without looking up its roads.
    def maps(film):
        return RoutePassages([outing(8.5, SHARES)], replace(film, surfaces=None))

    monkeypatch.setattr(step, "_FIRST", (maps,))
    # WHY: the encoder and the map kernels can fail independently.
    found(backend)
    monkeypatch.setattr(gpu_work, "kernels_run_on_a_gpu", lambda: kernels)
    film = FilmContext(tmp_path, "special_day", (), canvas=(1920, 1080))
    config = Config(effects={"level": level}, hardware={"enabled": enabled})
    planned = production_step(config, film).plan(film_of())
    assert {unit.effect for unit in planned.units} == {expected}

    replay = usable_plan(_render(tmp_path, config))
    assert replay.units == tuple(replace(unit, effect=expected) for unit in saved_map.units)
    assert replay.lengths == saved_map.lengths


@pytest.mark.parametrize(
    ("most", "in_4k", "has"),
    [
        (Level.NONE, False, set()),
        # Shipped effects all have a level; one of a test needn't.
        (Level.LIGHT, False, {None, "light", "nobody said"}),
        (Level.MEDIUM, False, {None, "light", "nobody said", "large"}),
        (Level.MEDIUM, True, {None, "light", "nobody said"}),
        (Level.HEAVY, True, {None, "light", "nobody said", "large", "heavy"}),
    ],
)
def test_a_level_holds_those_before_it(most, in_4k, has):
    effects = (None, "light", "large", "heavy", "nobody said")
    assert {effect for effect in effects if level_of(effect, in_4k=in_4k) <= most} == has


@pytest.mark.parametrize(
    ("canvas", "chip", "planned"),
    [
        ((1080, 1920), HWAccelBackend.NONE, ["large"]),
        ((2160, 3840), HWAccelBackend.NONE, []),
        ((2160, 3840), HWAccelBackend.APPLE, ["large"]),
        (None, HWAccelBackend.NONE, ["large"]),
    ],
)
def test_an_effect_heavy_in_4k_is_planned_by_the_films_own_size(
    tmp_path, monkeypatch, found, canvas, chip, planned
):
    """`--resolution` can ask for another size than the settings: the film's own one counts."""
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(LARGE),))
    found(chip)

    made = production_step(Config(), replace(_film(tmp_path), canvas=canvas))

    assert [unit.effect for unit in made.plan(cut_of()).units] == planned


@pytest.mark.parametrize(
    ("backend", "chip"),
    [
        (HWAccelBackend.NVIDIA, True),
        (HWAccelBackend.APPLE, True),
        # These encode; the film's frames are the processor's work.
        (HWAccelBackend.QSV, False),
        (HWAccelBackend.VAAPI, False),
        (HWAccelBackend.NONE, False),
    ],
)
def test_the_machine_is_the_one_the_render_finds(found, backend, chip):
    found(backend)
    assert has_graphics_chip(Config()) is chip
    assert not has_graphics_chip(Config(hardware={"enabled": False}))


def test_a_lighter_layout_takes_the_place_of_one_that_takes_too_much():
    def planned(most):
        return DynamicStep(7, (Maker(HEAVY, LIGHT),), ceiling=lambda: most).plan(cut_of())

    assert [unit.effect for unit in planned(Level.HEAVY).units] == ["heavy"]
    assert [unit.effect for unit in planned(Level.MEDIUM).units] == ["light"]


def test_a_layout_over_budget_leaves_the_same_plan_as_no_layout():
    plan = DynamicStep(7, (Maker(HEAVY),), ceiling=lambda: Level.MEDIUM).plan(cut_of())

    assert plan == DynamicStep(7).plan(cut_of())


def _film(tmp_path):
    return FilmContext(tmp_path, "year_in_review", ())


def test_makers_know_the_ceiling(tmp_path, monkeypatch, found):
    asked = []
    monkeypatch.setattr(step, "_MAKERS", (asked.append,))
    found(HWAccelBackend.NVIDIA)

    made = production_step(Config(), _film(tmp_path))

    assert made is not None and made.ceiling() is Level.HEAVY
    assert [film.ceiling() for film in asked] == [Level.HEAVY]


def test_a_film_for_a_render_worker_plans_no_effects_and_says_so(tmp_path, caplog):
    config = Config()
    with_worker(config)

    with every_warning_said_again(), caplog.at_level(logging.WARNING):
        assert production_step(config, _film(tmp_path)) is None
        assert production_step(config, _film(tmp_path)) is None

    [said] = [row.message for row in caplog.records if "render worker" in row.message]
    assert "Update the render worker" in said


@pytest.mark.parametrize("gpu", [True, False])
def test_a_worker_that_draws_effects_is_the_machine_they_are_chosen_for(
    tmp_path, monkeypatch, found, gpu
):
    found(HWAccelBackend.NONE if gpu else HWAccelBackend.APPLE)
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(HEAVY, LIGHT),))
    config = Config()
    with_worker(config, ["light", "heavy"], gpu=gpu)

    made = production_step(config, _film(tmp_path))

    assert has_graphics_chip(config) is gpu
    assert [unit.effect for unit in made.plan(cut_of()).units] == ["heavy" if gpu else "light"]


_LLM = {"enabled": True, "model": "a-model"}
_WORKER = {"worker_base_url": "https://worker.example/render"}


def _known_worker(settings):
    config = Config(**settings)
    if config.render.enabled:
        with_worker(config)
    return config


@pytest.mark.parametrize("inference_answers", [True, False])
@pytest.mark.parametrize(
    ("tier", "chip", "most"),
    [
        # Chosen, the tier decides whatever renders.
        ("basic", HWAccelBackend.APPLE, Level.MEDIUM),
        ("basic", HWAccelBackend.NONE, Level.MEDIUM),
        ("gpu", HWAccelBackend.APPLE, Level.HEAVY),
        ("gpu", HWAccelBackend.NONE, Level.HEAVY),
        ("full", HWAccelBackend.NONE, Level.HEAVY),
        # Left to the app, what renders decides, not an inference service somewhere else.
        ("auto", HWAccelBackend.NVIDIA, Level.HEAVY),
        ("auto", HWAccelBackend.NONE, Level.MEDIUM),
    ],
)
def test_auto_goes_by_the_chosen_tier_and_else_the_machine_that_renders(
    monkeypatch, found, tier, chip, most, inference_answers
):
    monkeypatch.setattr(
        tiers, "inference_acceleration", lambda _service: (inference_answers, "A service")
    )
    found(chip)

    config = Config(tier=tier, llm=_LLM)

    if tier == "auto":
        assert config.tier == ("full" if inference_answers else "basic")
    assert ceiling(config) is most
    # A level somebody chose counts on any machine, up as well as down.
    for level in ("light", "medium", "heavy"):
        asked = Config(tier=tier, llm=_LLM, effects={"level": level})
        assert ceiling(asked) is Level[level.upper()]
        with_worker(asked)
        assert ceiling(asked) is Level.NONE


@pytest.mark.parametrize("tier", ["basic", "gpu", "auto"])
def test_effects_switched_off_plan_nothing_on_any_tier(tmp_path, tier):
    config = Config(tier=tier, effects={"level": "off"})

    assert production_step(config, _film(tmp_path)) is None


def test_a_saved_film_keeps_its_effects_on_another_machine_but_not_past_a_lower_level():
    on = Config(tier="basic").effects

    assert allowed(on, "heavy") and allowed(on, "light")
    light = Config(effects={"level": "light"}).effects
    assert allowed(light, "light") and not allowed(light, "large")
    medium = Config(effects={"level": "medium"}).effects
    assert allowed(medium, "large") and not allowed(medium, "large", in_4k=True)
    assert not allowed(Config(effects={"level": "off"}).effects, "light")


@pytest.mark.parametrize(
    ("settings", "chip", "status", "says"),
    [
        ({"effects": {"level": "off"}}, HWAccelBackend.APPLE, CheckStatus.SKIPPED, "off"),
        ({"render": _WORKER}, HWAccelBackend.APPLE, CheckStatus.WARNING, "render worker"),
        ({"tier": "basic"}, HWAccelBackend.APPLE, CheckStatus.OK, "Up to medium"),
        ({"effects": {"level": "light"}}, HWAccelBackend.NONE, CheckStatus.OK, "Up to light"),
        ({"effects": {"level": "heavy"}}, HWAccelBackend.NONE, CheckStatus.WARNING, "processor"),
        ({"tier": "gpu"}, HWAccelBackend.APPLE, CheckStatus.OK, "Up to heavy"),
    ],
)
def test_preflight_says_which_effects_a_film_may_use(found, settings, chip, status, says):
    found(chip)

    row = check_effects(_known_worker(settings))

    assert row.status is status
    assert says in row.message


def test_a_film_without_a_unit_to_choose_never_looks_for_a_graphics_chip(tmp_path, monkeypatch):
    # The search starts FFmpeg several times, and most of selection may run without it.
    monkeypatch.setattr(
        hardware, "detect_hardware_acceleration", lambda *_: pytest.fail("nobody asked")
    )
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(),))

    made = production_step(Config(), _film(tmp_path))

    assert made is not None and made.plan(cut_of()).units == ()


@pytest.mark.parametrize("gpu", [True, False])
def test_a_map_that_a_worker_draws_goes_by_what_the_worker_has(monkeypatch, gpu):
    from immich_memories.analysis.dynamic.cost import maps_can_follow

    monkeypatch.setattr(
        "immich_memories.route_map.gpu_view.draws_quickly",
        lambda: pytest.fail("this machine doesn't draw it"),
    )
    config = Config(render=_WORKER)
    with_worker(config, ["light", "heavy"], gpu=gpu)

    assert maps_can_follow(config) is gpu


def test_no_local_map_probe_when_hardware_is_disabled(monkeypatch):
    # WHY: disabled hardware must not start a kernel process.
    monkeypatch.setattr(
        "immich_memories.route_map.gpu_view.draws_quickly",
        lambda: pytest.fail("hardware is disabled"),
    )
    config = Config(hardware={"enabled": False})
    assert not cost.maps_can_follow(config)
    assert not cost.can_tilt_map(config)


@pytest.mark.parametrize(
    ("gpu", "maps", "view"),
    [
        (True, [ROUTE_ABOVE, ROUTE_TILTED], ROUTE_TILTED),
        (True, [ROUTE_ABOVE], ROUTE_ABOVE),
        (False, [ROUTE_ABOVE, ROUTE_TILTED], ROUTE_ABOVE),
        (False, [ROUTE_TILTED], None),
    ],
)
def test_a_saved_map_uses_only_views_the_worker_can_draw(tmp_path, saved_map, gpu, maps, view):
    config = Config(effects={"level": "heavy"}, hardware={"enabled": False})
    with_worker(config, maps, gpu=gpu)
    plan = usable_plan(_render(tmp_path, config))
    if view is None:
        assert plan is None
    else:
        assert plan.units == tuple(replace(unit, effect=view) for unit in saved_map.units)


def test_a_worker_that_lost_its_gpu_omits_the_tilted_view_it_was_sent(tmp_path, saved_map):
    local = Config(effects={"level": "heavy"}, hardware={"enabled": False})
    received = replace(_render(tmp_path, local), film_effects=FilmEffects(saved_map))
    assert usable_plan(received) is None


@pytest.mark.parametrize(
    ("gb", "expected"), [(2, set()), (3, {WALL}), (4, {WALL, OPENING, ROUTE_TILTED})]
)
def test_auto_rechecks_memory_on_the_worker_before_drawing(
    tmp_path, saved_map, monkeypatch, found, gb, expected
):
    # WHY: a worker has GPU map support but a smaller memory limit than the app.
    found(HWAccelBackend.NVIDIA)
    monkeypatch.setattr(gpu_work, "kernels_run_on_a_gpu", lambda: True)
    monkeypatch.setattr(
        memory_budget,
        "memory_budget",
        lambda: memory_budget.MemoryBudget(gb * 2**30, "container limit"),
    )
    wall = group("p4", "p5", least=11, comfortable=11)
    arch = replace(join("p1", "p2"), effect=OPENING)
    sent = replace(saved_map, units=(*saved_map.units, wall, arch))
    received = replace(_render(tmp_path, Config()), film_effects=FilmEffects(sent))
    usable = usable_plan(received)
    assert ({unit.effect for unit in usable.units} if usable else set()) == expected
