"""`runs why` and the run's report say what became of a picture looked at for a group."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial
from immich_memories.operations.extra_picture_note import extra_picture_note
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.report import build_report
from immich_memories.tracking.report_privacy import ReportPrivacy
from immich_memories.tracking.timing import Collector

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
