"""What a machine can draw is settled before the film is planned, never at its render."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from immich_memories.analysis.dynamic import cost, step
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import (
    Cost,
    Machine,
    allowance,
    rendering_machine,
    runs_on,
)
from immich_memories.analysis.dynamic.step import DynamicStep, allowed, production_step
from immich_memories.analysis.dynamic.units import plan_from, plan_record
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
        cost, "COSTS", {"light": Cost.CHEAP, "heavy": Cost.HEAVY, "large": Cost.HEAVY_IN_4K}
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
    ("machine", "allowed"),
    [
        (Machine.GPU, {None, "light", "heavy", "nobody said"}),
        # Shipped effects all say what they cost; one of a test needn't.
        (Machine.CPU, {None, "light", "nobody said"}),
        (Machine.WORKER, set()),
    ],
)
def test_what_each_machine_draws(machine, allowed):
    effects = (None, "light", "heavy", "nobody said")
    assert {effect for effect in effects if runs_on(effect, machine)} == allowed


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
    ("backend", "machine"),
    [
        (HWAccelBackend.NVIDIA, Machine.GPU),
        (HWAccelBackend.APPLE, Machine.GPU),
        # These encode; the film's frames are the processor's work.
        (HWAccelBackend.QSV, Machine.CPU),
        (HWAccelBackend.VAAPI, Machine.CPU),
        (HWAccelBackend.NONE, Machine.CPU),
    ],
)
def test_the_machine_is_the_one_the_render_finds(found, backend, machine):
    found(backend)
    assert rendering_machine(Config()) is machine
    assert rendering_machine(Config(hardware={"enabled": False})) is Machine.CPU


def test_a_lighter_layout_takes_the_place_of_one_too_heavy_for_the_machine():
    def planned(machine):
        return DynamicStep(7, (Maker(HEAVY, LIGHT),), machine=lambda: machine).plan(cut_of())

    assert [unit.effect for unit in planned(Machine.GPU).units] == ["heavy"]
    assert [unit.effect for unit in planned(Machine.CPU).units] == ["light"]


def test_nothing_is_planned_when_all_is_too_heavy():
    plan = DynamicStep(7, (Maker(HEAVY),), machine=lambda: Machine.CPU).plan(cut_of())

    assert (plan.units, plan.lengths) == ((), {})


def test_the_plan_keeps_the_machine_it_was_made_for():
    plan = DynamicStep(7, (Maker(HEAVY),), machine=lambda: Machine.GPU).plan(cut_of())

    assert plan_from(plan_record(plan)).machine == "gpu"
    # One kept without it is read as before.
    assert plan_from(plan_record(replace(plan, machine=None))).units == plan.units


def _film(tmp_path):
    return FilmContext(tmp_path, "year_in_review", ())


def test_makers_know_the_machine(tmp_path, monkeypatch, found):
    asked = []
    monkeypatch.setattr(step, "_MAKERS", (asked.append,))
    found(HWAccelBackend.NVIDIA)

    made = production_step(Config(), _film(tmp_path))

    assert made is not None and made.machine() is Machine.GPU
    assert [film.machine() for film in asked] == [Machine.GPU]


def test_a_film_for_a_render_worker_plans_no_effects_and_says_so(tmp_path, caplog):
    config = Config()
    with_worker(config)

    with every_warning_said_again(), caplog.at_level(logging.WARNING):
        assert production_step(config, _film(tmp_path)) is None
        assert production_step(config, _film(tmp_path)) is None

    [said] = [row.message for row in caplog.records if "render worker" in row.message]
    assert "Update the render worker" in said


@pytest.mark.parametrize(("gpu", "machine"), [(True, Machine.GPU), (False, Machine.CPU)])
def test_a_worker_that_draws_effects_is_the_machine_they_are_chosen_for(
    tmp_path, monkeypatch, found, gpu, machine
):
    found(HWAccelBackend.APPLE if machine is Machine.CPU else HWAccelBackend.NONE)
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: Maker(HEAVY, LIGHT),))
    config = Config()
    with_worker(config, ["light", "heavy"], gpu=gpu)

    made = production_step(config, _film(tmp_path))

    assert rendering_machine(config) is machine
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
    ("tier", "chip", "machine"),
    [
        # Chosen, the tier decides whatever renders.
        ("basic", HWAccelBackend.APPLE, Machine.CPU),
        ("basic", HWAccelBackend.NONE, Machine.CPU),
        ("gpu", HWAccelBackend.APPLE, Machine.GPU),
        ("gpu", HWAccelBackend.NONE, Machine.GPU),
        ("full", HWAccelBackend.NONE, Machine.GPU),
        # Left to the app, what renders decides, not an inference service somewhere else.
        ("auto", HWAccelBackend.NVIDIA, Machine.GPU),
        ("auto", HWAccelBackend.NONE, Machine.CPU),
    ],
)
def test_the_tier_decides_when_chosen_and_else_the_machine_that_renders(
    monkeypatch, found, tier, chip, machine, inference_answers
):
    monkeypatch.setattr(
        tiers, "inference_acceleration", lambda _service: (inference_answers, "A service")
    )
    found(chip)

    config = Config(tier=tier, llm=_LLM)

    if tier == "auto":
        assert config.tier == ("full" if inference_answers else "basic")
    assert allowance(config) is machine
    # Leaving the heavy ones out goes for every tier; asking for them adds none on basic.
    assert allowance(Config(tier=tier, llm=_LLM, effects={"heavy": False})) is Machine.CPU
    elsewhere = Config(tier=tier, llm=_LLM)
    with_worker(elsewhere)
    assert allowance(elsewhere) is Machine.WORKER


@pytest.mark.parametrize("tier", ["basic", "gpu", "auto"])
def test_effects_switched_off_plan_nothing_on_any_tier(tmp_path, tier):
    config = Config(tier=tier, effects={"enabled": False})

    assert production_step(config, _film(tmp_path)) is None


def test_a_saved_film_keeps_its_effects_when_the_tier_changes_but_not_when_they_are_off():
    on = Config(tier="basic").effects

    assert allowed(on, HEAVY) and allowed(on, LIGHT)
    assert not allowed(Config(effects={"heavy": False}).effects, HEAVY)
    assert allowed(Config(effects={"heavy": False}).effects, LIGHT)
    assert not allowed(Config(effects={"enabled": False}).effects, LIGHT)


@pytest.mark.parametrize(
    ("settings", "chip", "status", "says"),
    [
        ({"effects": {"enabled": False}}, HWAccelBackend.APPLE, CheckStatus.SKIPPED, "off"),
        ({"render": _WORKER}, HWAccelBackend.APPLE, CheckStatus.WARNING, "render worker"),
        ({"tier": "basic"}, HWAccelBackend.APPLE, CheckStatus.OK, "plain processor"),
        ({"tier": "gpu"}, HWAccelBackend.NONE, CheckStatus.WARNING, "no graphics chip"),
        ({"tier": "gpu"}, HWAccelBackend.APPLE, CheckStatus.OK, "All"),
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
