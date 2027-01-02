"""`runs why` and the run's report say what became of a picture looked at for a group."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
from immich_memories.analysis.dynamic.units import plan_record
from immich_memories.analysis.runtime.group_counts import count_extra_pictures
from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial
from immich_memories.operations.extra_picture_note import extra_picture_note
from immich_memories.operations.groups_in_cut import groups_in_cut
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.report import build_report
from immich_memories.tracking.report_privacy import ReportPrivacy
from immich_memories.tracking.timing import Collector, collecting
from tests.test_face_passage import _faces, _planned, _with
from tests.test_many_pictures import _film

TAKEN = datetime(2030, 5, 1, tzinfo=UTC)


@pytest.fixture
def attempt(tmp_path):
    offered = ExtraPicture(
        "offered", TAKEN, "m1", 1, "shot", "moment", "close family", False, 1.0, "portrait"
    )
    material = GroupMaterial(
        extras=(offered,), refused={"facts": ("old",), "repeat": ("copy",)}, not_looked_at=("rest",)
    )
    plan = {"carriers": [], "group_material": material.as_record()}
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    return tmp_path


@pytest.mark.parametrize(
    ("asset_id", "words"),
    [
        (
            "offered",
            "could support a group: more of the moment of a shot in the film, close family",
        ),
        ("copy", "not shown in a group: it repeats a picture the film already shows"),
        ("old", "immich-memories prepare --year YYYY --month M"),
        ("rest", "more pictures than one film looks at"),
    ],
)
def test_why_says_what_an_extra_picture_is_for_or_why_it_stayed_out(attempt, asset_id, words):
    assert words in extra_picture_note(attempt, asset_id)


def test_why_says_nothing_about_a_picture_or_a_film_nobody_asked_about(attempt, tmp_path_factory):
    assert extra_picture_note(attempt, "someone-else") == ""
    assert extra_picture_note(None, "offered") == ""
    assert extra_picture_note(tmp_path_factory.mktemp("no-plan"), "offered") == ""


def _report(**diagnostics):
    run = RunMetadata(run_id="run", created_at=TAKEN)
    report = build_report(run, Collector(), privacy=ReportPrivacy(), diagnostics=diagnostics)
    return report.data


def test_the_report_counts_extra_pictures_and_names_none():
    counts = {"usable": 4, "used": 0, "not_looked_at": 1}

    section = _report(
        extra_pictures=counts | {"refused": {"facts": 3, "repeat": 2}, "secret": "asset-1"}
    )["extra_pictures"]

    advice = section.pop("advice")
    assert section == counts | {"refused": {"facts": 3, "repeat": 2}}
    assert "immich-memories prepare --year" in advice


def test_the_report_gives_no_advice_when_every_fact_is_there():
    found = {"usable": 4, "refused": {"repeat": 2}}

    assert "advice" not in _report(extra_pictures=found)["extra_pictures"]
    assert "extra_pictures" not in _report()


def test_report_counts_frames_of_a_burst_once_even_when_a_wall_can_use_one_too():
    material = _film(extras_a_day=4).material
    frames = material.extras[:3]
    record = GroupMaterial(
        extras=frames[:1], bursts={"shot": frames}, refused={"repeat": (frames[1].asset_id,)}
    ).as_record()
    with collecting() as collected:
        count_extra_pictures(record, None)
    counts = _report(**collected.diagnostics)["extra_pictures"]
    assert counts["burst"] == counts["usable"] == 3
    assert counts["used"] == counts["refused"]["repeat"] == 0


def test_why_says_when_a_face_is_used_even_if_it_would_repeat_a_photo_in_a_wall(tmp_path):
    cut = _with(_film(shots=150), _faces(52))
    key = "face-01"
    material = replace(cut.material, refused={"repeat": (key,)})
    plan = {"carriers": [], "group_material": material.as_record()}
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    record = plan_record(_planned(replace(cut, material=material)))
    (tmp_path / DYNAMIC_PLAN_FILE).write_text(json.dumps(record))

    note = extra_picture_note(tmp_path, key)
    assert "shown in a group" in note and "face run" in note
    assert "not shown" not in note


def test_why_distinguishes_a_spare_from_a_picture_the_group_plans_to_show(tmp_path):
    cut = _film(extras_a_day=24)
    plan = {"carriers": [], "group_material": cut.material.as_record()}
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    groups = _planned(cut)
    (tmp_path / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(groups)))
    unit = groups.units[0]
    spare = next(row for row in unit.pictures if row.options.get(SPARE))

    assert "shown in a group" in extra_picture_note(tmp_path, unit.extra[0])
    assert "spare" in extra_picture_note(tmp_path, spare.asset_id)


def test_report_counts_the_faces_and_groups_on_the_storyboard_once_each(tmp_path):
    cut = _with(_film(shots=60, extras_a_day=24), _faces(40))
    material = replace(
        cut.material, refused={"repeat": ("face-01", "copy")}, not_looked_at=("face-02",)
    )
    groups = _planned(replace(cut, material=material))
    (tmp_path / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(groups)))
    on_screen = {key for group in groups_in_cut(tmp_path) for key in group.extra}
    assert {"face-01", "face-02"} <= on_screen
    assert any(row.options.get(SPARE) for unit in groups.units for row in unit.pictures)

    with collecting() as collected:
        count_extra_pictures(material.as_record(), groups)
    counts = _report(**collected.diagnostics)["extra_pictures"]
    assert counts["used"] == len(on_screen)
    assert counts["usable"] == len(cut.material.extras) + 40
    assert counts["refused"] == {"repeat": 1}
    assert counts["not_looked_at"] == 0
