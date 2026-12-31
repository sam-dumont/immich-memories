"""Extra pictures on their way from the search into a film's plan of effects."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.many_pictures import many_pictures
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import Need, Picture, Unit
from immich_memories.analysis.preparation.detectors import DETECTOR_VERSIONS
from immich_memories.analysis.runtime.backend import ProductionPostCardBackend
from immich_memories.analysis.runtime.group_counts import count_extra_pictures
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.analysis.structure.group_material import (
    SCENERY,
    ExtraPicture,
    GroupMaterial,
)
from immich_memories.config.loader import Config
from immich_memories.planning.auto_duration import DURATION_FROM_MATERIAL
from immich_memories.processing import memory_budget
from immich_memories.processing.editorial_timing import build_editorial_timing_policy
from immich_memories.processing.render_inputs import RENDER_INPUTS_FILE
from immich_memories.processing.shot_layout import FilmScreen
from immich_memories.tracking.timing import collecting
from tests import test_editorial_selected_preparation
from tests.test_dynamic_film import _library
from tests.test_dynamic_fit import cut_of, group
from tests.test_dynamic_plan import Maker
from tests.test_editorial_preparation import remember_head_rows, successful_ports
from tests.test_editorial_selected_preparation import _film

pytestmark = pytest.mark.usefixtures("effects_on")

TAKEN = datetime(2030, 5, 1, tzinfo=UTC)


def extra(name, who=""):
    return ExtraPicture(name, TAKEN, "", 5, "p5", "period", who, False, 1.0, "portrait")


OFFER = GroupMaterial(
    extras=(extra("x"), extra("y"), extra("hill", SCENERY), extra("lake", SCENERY)),
    refused={"private room": ("secret",)},
)


class Grouping(Maker):
    """Uses extra pictures, and may have some in mind."""

    def __init__(self, *units, asks=()):
        super().__init__(*units)
        self.extra_pictures = asks


def wall(first, second, *extras):
    return group(first, second, extra=extras, least=8, comfortable=10)


def planned(*makers):
    return DynamicStep(7, makers, OFFER).plan(cut_of())


def test_a_group_shows_the_extra_pictures_it_was_offered():
    [unit] = planned(Grouping(wall("p5", "p6", "x", "hill"))).units

    assert unit.extra == ("x", "hill")


@pytest.mark.parametrize("pictures", [("x", "secret"), ("nobody-knows",), ("hill", "lake")])
def test_a_group_with_a_picture_it_may_not_show_is_left_out_alone(pictures):
    plan = planned(Grouping(wall("p5", "p6", *pictures), wall("p5", "p6", "x")))

    assert [unit.extra for unit in plan.units] == [("x",)]


def test_a_later_maker_is_offered_what_is_left():
    late = Grouping()
    planned(Grouping(wall("p5", "p6", "x")), late)

    [cut] = late.cuts
    assert [row.asset_id for row in cut.material.extras] == ["y", "hill", "lake"]


def test_a_film_looks_for_extra_pictures_only_when_a_maker_uses_them():
    plain = Grouping(asks=None)

    assert DynamicStep(7).extra_pictures is None
    assert DynamicStep(7, (plain,)).extra_pictures is None
    assert DynamicStep(7, (plain, Grouping())).extra_pictures == ()
    step = DynamicStep(7, (Grouping(asks=("b", "a")), Grouping(asks=("a",))))
    assert step.extra_pictures == ("a", "b")


def test_a_maker_that_cannot_say_which_pictures_it_needs_costs_the_others_nothing(caplog):
    class Lost(Maker):
        @property
        def extra_pictures(self):
            raise RuntimeError("a bug in a maker")

    assert DynamicStep(7, (Lost(), Grouping(asks=("a",)))).extra_pictures == ("a",)
    assert "could not say which pictures" in caplog.text


def test_the_run_counts_what_was_found_and_used():
    record = OFFER.as_record()
    with collecting() as collected:
        count_extra_pictures(record, planned(Grouping(wall("p5", "p6", "x"))))
        with_plan = collected.diagnostics["extra_pictures"]
        count_extra_pictures(record, None)
        without = collected.diagnostics["extra_pictures"]

    assert with_plan == {
        "usable": 4, "used": 1, "refused": {"private room": 1}, "not_looked_at": 0
    }  # fmt: skip
    assert without["used"] == 0


def test_a_film_nobody_asked_extra_pictures_of_counts_none():
    with collecting() as collected:
        count_extra_pictures(None, SimpleNamespace(units=()))

    assert "extra_pictures" not in collected.diagnostics


def everything(directory):
    """Each file a film keeps of its cut, but for what is written about the extra pictures."""
    plan = json.loads((directory / "plan.private.json").read_text())
    found = plan.pop(GROUP_MATERIAL, None)
    return found, plan["carriers"], (directory / RENDER_INPUTS_FILE).read_bytes()


class Asking(Grouping):
    """Built for one film: it reads the settled cut, and shows the first extra pictures."""

    def __init__(self, film, asks=()):
        super().__init__(asks=asks)
        plan = json.loads((film.artifact_dir / "plan.private.json").read_text())
        self.settled = [row["asset_id"] for row in plan["carriers"]]

    def units(self, cut):
        self.cuts.append(cut)
        first = cut.material.extras[0]
        together = [row for row in cut.material.extras if row.after == first.after][:2]
        pictures = tuple(
            Picture(r.asset_id, "extra", taken_at=r.taken.isoformat()) for r in together
        )
        before = cut.shots[first.after - 1].asset_id
        yield Unit("run", pictures, "wall", at="after", anchor=before, needs=(Need(1, 4, 6),))


def photographs(calls, *rest):
    """The usual synthetic facts, with every picture read as a photograph."""
    ports = successful_ports(calls, *rest)

    def detectors(**kwargs):
        done = ports.detectors(**kwargs)
        head = "doc_docling"
        read = {"head": head, "version": DETECTOR_VERSIONS[head], "label": "photograph"}
        remember_head_rows(
            kwargs["store"],
            [
                {"asset_id": asset_id, "confidence": 0.9, "encoder_key": "test"} | read
                for asset_id in kwargs["pending"].get(head, ())
            ],
        )
        return done

    return replace(ports, detectors=detectors)


def made(directory, monkeypatch, tier, *makers, **context):
    """A film through the whole runtime, and the makers that were built for it."""
    built = []

    def noted(build):
        def one(film):
            built.append(build(film))
            return built[-1]

        return one

    monkeypatch.setattr(step, "_MAKERS", tuple(map(noted, makers)))
    # WHY: the models that read a picture are outside; the usual fake calls them all documents.
    monkeypatch.setattr(test_editorial_selected_preparation, "successful_ports", photographs)
    # WHY: `_film` points the process at its own store; the fixture puts it back.
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", "")
    with collecting() as collected:
        _film(
            directory, _library(), tier=tier,
            render_timing=build_editorial_timing_policy(
                config=Config(), target_seconds=60, memory_type="monthly_highlights"
            ),
            **context,
        )  # fmt: skip
    [inputs] = directory.glob(f"artifacts/**/{RENDER_INPUTS_FILE}")
    return inputs.parent, built, collected.diagnostics.get("extra_pictures")


@pytest.mark.parametrize("tier", ["basic", "gpu"])
def test_makers_are_asked_once_the_cut_is_settled_and_the_cut_stays(tmp_path, monkeypatch, tier):
    # Only a film whose length the app chose grows for a group.
    grows = {"duration_source": DURATION_FROM_MATERIAL}
    plain, _, no_count = made(
        tmp_path / "plain", monkeypatch, tier, lambda _: Grouping(asks=None), **grows
    )
    asked, [maker], counted = made(tmp_path / "asked", monkeypatch, tier, Asking, **grows)

    nothing, *today = everything(plain)
    found, *same = everything(asked)
    assert nothing is None and no_count is None
    assert same == today
    assert maker.settled == [row["asset_id"] for row in today[0]]
    offered = GroupMaterial.from_record(found)
    [cut] = maker.cuts
    assert cut.material == offered
    assert not {row.asset_id for row in offered.extras} & set(maker.settled)
    [unit] = read_dynamic_plan(asked).units
    assert counted["used"] == len(unit.extra) > 0
    assert counted["usable"] == len(offered.extras)


def test_a_search_that_cannot_start_leaves_the_film_as_it_is(tmp_path, monkeypatch, caplog):
    plain, *_ = made(tmp_path / "plain", monkeypatch, "basic", lambda _: None)

    def broken(*_args, **_kwargs):
        raise RuntimeError("the readers don't open again")

    # WHY: only the search opens readers for pictures an effect has in mind.
    effects = ProductionPostCardBackend._effects
    monkeypatch.setattr(
        ProductionPostCardBackend,
        "_effects",
        lambda self, source, resources: (
            effects(self, source, resources) if source.extra_pictures is None else broken()
        ),
    )
    asked, *_ = made(tmp_path / "asked", monkeypatch, "basic", Asking)

    assert everything(asked) == everything(plain)
    assert read_dynamic_plan(asked) is None
    assert "it is made without them" in caplog.text


@pytest.mark.parametrize(("gigabytes", "groups"), [(4, False), (8, True)])
def test_a_4k_film_plans_its_groups_only_where_there_is_memory_to_draw_them(
    tmp_path, monkeypatch, gigabytes, groups
):
    limits = tmp_path / "cgroup"
    limits.mkdir()
    (limits / "memory.max").write_text(str(gigabytes * 2**30))
    # WHY: the memory limit is the machine's.
    monkeypatch.setattr(memory_budget, "_CGROUP", limits)
    monkeypatch.setattr(memory_budget, "_physical_ram", lambda: 64 * 2**30)

    screen = FilmScreen((2160, 3840), "blur")
    directory, [maker], looked = made(
        tmp_path, monkeypatch, "gpu", many_pictures, film_screen=screen
    )

    assert (maker is not None) == groups
    # Nor does the film look for pictures it has no use for.
    assert (looked is not None) == groups
    assert read_dynamic_plan(directory) is not None
