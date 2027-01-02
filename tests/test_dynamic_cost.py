"""What a machine can draw is settled before the film is planned, never at its render."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic import cost, step
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import (
    Level,
    allowed,
    ceiling,
    has_graphics_chip,
    level_of,
)
from immich_memories.analysis.dynamic.step import DynamicStep, production_step
from immich_memories.config import tiers
from immich_memories.config.loader import Config
from immich_memories.config.unsupported import every_warning_said_again
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_effects import check_effects
from immich_memories.processing import hardware
from immich_memories.processing.hardware import HWAccelBackend, HWAccelCapabilities
from tests.render_workers import with_worker
from tests.test_dynamic_fit import cut_of, group
from tests.test_dynamic_plan import Maker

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
