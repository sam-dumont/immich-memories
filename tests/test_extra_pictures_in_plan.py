"""Extra pictures on their way from the search into a film's plan of effects."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from immich_memories.analysis.corpus.trace import Trace
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.reading.people_identities import adapt_editorial_people
from immich_memories.analysis.runtime.backend import ProductionPostCardBackend
from immich_memories.analysis.runtime.composition import EditorialRunContext
from immich_memories.analysis.runtime.ports import EditorialRuntimePorts
from immich_memories.analysis.runtime.settled_cut import count_extra_pictures
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.extra_pictures import GROUP_MATERIAL
from immich_memories.analysis.structure.group_material import (
    SCENERY,
    ExtraPicture,
    GroupMaterial,
)
from immich_memories.tracking.timing import collecting
from tests.test_dynamic_fit import cut_of, group
from tests.test_dynamic_plan import Maker
from tests.test_editorial_depth_fill import _apart
from tests.test_extra_pictures import library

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
    return DynamicStep(7, makers).plan(replace(cut_of(), material=OFFER))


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


def edited(source, dynamic_step):
    """The whole plan of a film edited through the runtime, with the makers this step has."""
    case = source.case
    backend = ProductionPostCardBackend(
        config=source.config,
        context=EditorialRunContext(
            case.key, case.label, case.product, case.ranges, case.target_seconds,
            source.artifact_dir,
        ),
        people=adapt_editorial_people({}),
        thumbnail_cache=object(),
        store=source.store,
        bank_root=source.bank_dir,
        ports=EditorialRuntimePorts(
            dynamic_step=dynamic_step,
            structure_ports_factory=lambda captured: StructurePlannerPorts(
                judge=NoModelJudge(), rules=RuleStructureReader(captured), thumbnail_hash=_apart
            ),
        ),
    )  # fmt: skip
    backend.edit(source, trace=Trace())
    return backend.last_structure_result.plan


def test_the_runtime_looks_for_extra_pictures_when_a_maker_uses_them_and_keeps_the_cut(tmp_path):
    def broken(*_):
        raise RuntimeError("no step today")

    source = library(tmp_path)
    grouping = edited(source, lambda *_: DynamicStep(7, (Grouping(),)))
    others = [edited(source, step) for step in (lambda *_: None, lambda *_: DynamicStep(7), broken)]

    assert GroupMaterial.from_record(grouping[GROUP_MATERIAL]).extras
    for plan in others:
        assert GROUP_MATERIAL not in plan
        assert plan["carriers"] == grouping["carriers"]
