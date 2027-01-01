"""A picture asked for with `--include` comes in, or the run says why not."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from immich_memories.analysis.corpus.trace import Stage, Trace
from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.cli.asked_for import warn_of_missing_asked_for
from immich_memories.operations.storyboard import PLAN_FILE, TRACE_FILE
from tests.conftest import make_asset
from tests.immich_fakes import fake_immich_client
from tests.test_cli_runs_album import _finish_without_rendering
from tests.web_api_fixtures import config_in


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


def _warning_for_june(tmp_path, capsys, client, asked):
    attempt = _run(tmp_path, {asked: asked})
    _finish_without_rendering(config_in(tmp_path), client, attempt, None)
    return " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("in_bin", [True, False])
def test_deleted_picture_is_named(tmp_path, capsys, in_bin):
    # WHY: Immich can still return a picture in the bin, or answer 404.
    client = fake_immich_client()
    if in_bin:
        client.get_asset.return_value = make_asset("gone").model_copy(update={"is_trashed": True})
    else:
        client.get_asset.side_effect = ImmichNotFoundError("missing", status_code=404)
    printed = _warning_for_june(tmp_path, capsys, client, "gone")
    assert "It was deleted, or this account can't see it." in printed
    client.get_asset.assert_called_once_with("gone")


def test_picture_outside_the_film_names_its_local_date(tmp_path, capsys):
    # WHY: Immich records this picture in May even though its UTC time is in June.
    client = fake_immich_client()
    picture = make_asset("early", file_created_at=datetime(2024, 6, 1, 1))
    picture.local_date_time = datetime(2024, 5, 31, 23)
    client.get_asset.return_value = picture
    printed = _warning_for_june(tmp_path, capsys, client, "early")
    assert "It was taken on 2024-05-31, outside this film." in printed
    client.get_asset.assert_called_once_with("early")


def test_failed_lookup_keeps_the_pool_warning(tmp_path, capsys):
    # WHY: Immich can stop answering after the cut has been made.
    client = fake_immich_client()
    client.get_asset.side_effect = TimeoutError
    printed = _warning_for_june(tmp_path, capsys, client, "unread")
    assert "Not in this cut's pool." in printed


def test_picture_within_the_dates_keeps_the_pool_warning(tmp_path, capsys):
    # WHY: Immich can know a picture the cut never saw.
    client = fake_immich_client()
    client.get_asset.return_value = make_asset("other", file_created_at=datetime(2024, 6, 8))
    printed = _warning_for_june(tmp_path, capsys, client, "other")
    assert "Not in this cut's pool." in printed


def test_known_reason_needs_no_lookup(tmp_path, capsys):
    # WHY: even a working Immich server should see no request for a known reason.
    client = fake_immich_client()
    printed = _warning_for_june(tmp_path, capsys, client, "held")
    assert "held for the family" in printed
    client.get_asset.assert_not_called()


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
