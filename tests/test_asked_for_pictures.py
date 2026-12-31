"""A picture asked for with `--include` comes in, or the run says why not."""

from __future__ import annotations

import json

import pytest

from immich_memories.analysis.corpus.trace import Stage, Trace
from immich_memories.cli.asked_for import warn_of_missing_asked_for
from immich_memories.operations.storyboard import PLAN_FILE, TRACE_FILE


def _run(tmp_path, asked_for):
    trace = Trace(asked_for=asked_for, clips={"shown": "", "held": ""})
    notes = {"held": "held for the family"}
    trace.stages = [
        Stage("the cut", 1, 1, 0, 0, kept_ids=("shown",), lost_ids=("held",), notes=notes)
    ]
    shots = [{"asset_id": "shown", "members": ["shown", "in-the-burst"], "kind": "live"}]
    (tmp_path / PLAN_FILE).write_text(json.dumps({"carriers": shots}))
    (tmp_path / TRACE_FILE).write_text(json.dumps(trace.as_dict()))
    return tmp_path


def test_a_picture_that_stayed_out_is_named_with_the_reason(tmp_path, capsys):
    warn_of_missing_asked_for(_run(tmp_path, {"held": "held"}))
    printed = " ".join(capsys.readouterr().out.split())
    assert "held" in printed
    assert "--include" in printed
    assert "held for the family" in printed


def test_a_picture_the_run_never_saw_is_named_too(tmp_path, capsys):
    warn_of_missing_asked_for(_run(tmp_path, {"elsewhere": "elsewhere"}))
    assert "elsewhere" in capsys.readouterr().out


@pytest.mark.parametrize(
    "asked_for", [{}, {"shown": "shown"}, {"copy": "shown"}, {"in-the-burst": "in-the-burst"}]
)
def test_nothing_is_said_when_every_picture_came_in(tmp_path, capsys, asked_for):
    warn_of_missing_asked_for(_run(tmp_path, asked_for))
    assert not capsys.readouterr().out


def test_a_selected_picture_lost_to_the_time_limit_is_named(tmp_path, capsys):
    attempt = _run(tmp_path, {"copy": "shown"})
    warn_of_missing_asked_for(attempt, {"shown"})
    printed = " ".join(capsys.readouterr().out.split())
    assert "--include copy" in printed
    assert "requested duration" in printed


def test_a_run_without_a_record_says_nothing(tmp_path, capsys):
    warn_of_missing_asked_for(tmp_path)
    warn_of_missing_asked_for(None)
    assert not capsys.readouterr().out
