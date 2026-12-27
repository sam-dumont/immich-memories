"""A night whose Immich stayed away makes no film, says why, and tries that film again."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.failure_backoff import drop_backed_off
from immich_memories.automation.models import AutoOutcome, ProcessResult
from immich_memories.automation.runner import AutoRunner
from immich_memories.cli import main
from immich_memories.cli.auto_cmd import _auto_result_to_json, _print_auto_run_result
from immich_memories.cli.lost_shots import warn_of_lost_shots
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.operations.run_index import record_run_attempt
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.run_database import RunDatabase

LOST = "warn.shots_missing?count=3&planned=16"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        immich={"url": "http://immich.test:2283", "api_key": "test-key"},
        cache={"database": str(tmp_path / "test.db"), "directory": str(tmp_path / "cache")},
        notifications={"enabled": True, "urls": ["json://notify.test"]},
        title_screens={"locale": "fr"},
    )


CANDIDATE = MemoryCandidate(
    memory_type="monthly_highlights",
    category=CandidateCategory.MONTHLY_REVIEW,
    date_range_start=date(2024, 6, 1),
    date_range_end=date(2024, 6, 30),
    person_names=[],
    memory_key="monthly_highlights:2024-06-01:2024-06-30:",
    score=1.0,
    reason="last month",
    asset_count=120,
)


def _run(run_id: str, status: str, **extra: object) -> RunMetadata:
    now = datetime.now(tz=UTC)
    return RunMetadata(
        run_id=run_id, created_at=now, completed_at=now, status=status, warnings=[LOST], **extra
    )


@pytest.mark.feature("render.outlives-immich-restart")
def test_the_night_fails_by_name_and_the_next_one_may_try_the_same_film(config):
    runner = AutoRunner(config)

    def child(argv: list[str]) -> ProcessResult:
        flags = dict(arg[2:].split("=", 1) for arg in argv if arg.startswith("--") and "=" in arg)
        runner.db.save_run(
            _run(
                "given-up",
                "failed",
                source="auto",
                memory_key=CANDIDATE.memory_key,
                automation_attempt_id=flags["automation-attempt-id"],
            )
        )
        return ProcessResult(1, "", "a long transcript")

    runner.execute = child
    # WHY: discovery reads a live Immich, and sending is the network boundary.
    with (
        patch.object(runner, "suggest", return_value=[CANDIDATE]),
        patch("immich_memories.automation.notifications._deliver_each") as deliver,
    ):
        deliver.return_value = (1, None)
        result = runner.run_one(force=True, upload=True)

    assert result.outcome is AutoOutcome.FAILED
    assert result.reason.startswith("3 of 16 shots are missing from this film: Immich stopped")
    assert deliver.call_count == 1
    assert "3 plans sur 16 manquent" in deliver.call_args.args[2]["body"]
    assert runner.db.get_generated_memory_keys() == set()
    kept, _skipped = drop_backed_off(
        [CANDIDATE], runner.state.consecutive_failures_by_key(), datetime.now(tz=UTC)
    )
    assert kept == [CANDIDATE]


def test_the_command_ends_by_saying_how_many_shots_are_missing(config, tmp_path, capsys):
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    RunDatabase(open_store(config)).save_run(_run("finished", "completed"))
    record_run_attempt("finished", attempt, tmp_path / "film.mp4", store=open_store(config))

    warn_of_lost_shots(config, attempt)

    said = " ".join(capsys.readouterr().out.split())
    assert "Warning: 3 of 16 shots are missing from this film: Immich stopped answering" in said


@pytest.mark.parametrize("command", ["show", "story"])
def test_reading_the_run_again_says_how_many_shots_are_missing(config, tmp_path, command):
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    RunDatabase(open_store(config)).save_run(_run("finished", "completed"))
    record_run_attempt("finished", attempt, tmp_path / "film.mp4", store=open_store(config))

    # WHY: replaces the config file the command reads from the home folder.
    with patch("immich_memories.config.get_config", return_value=config):
        result = CliRunner().invoke(main, ["runs", command, "finished"], obj={"config": config})

    assert result.exit_code == 0, result.output
    assert "3 of 16 shots are missing from this film" in " ".join(result.output.split())


def test_auto_run_says_what_a_film_somebody_picked_is_missing(config, tmp_path, capsys):
    runner = AutoRunner(config)
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")

    def child(argv: list[str]) -> ProcessResult:
        flags = dict(arg[2:].split("=", 1) for arg in argv if arg.startswith("--") and "=" in arg)
        runner.db.save_run(
            _run(
                "picked",
                "completed",
                source="auto",
                memory_key=CANDIDATE.memory_key,
                automation_attempt_id=flags["automation-attempt-id"],
                output_path=str(film),
            )
        )
        return ProcessResult(0, "", "")

    runner.execute = child
    # WHY: discovery reads a live Immich.
    with patch.object(runner, "suggest", return_value=[CANDIDATE]):
        result = runner.run_one(force=True, candidate_key=CANDIDATE.memory_key)

    assert result.outcome is AutoOutcome.COMPLETED
    _print_auto_run_result(result)
    said = " ".join(capsys.readouterr().out.split())
    assert "3 of 16 shots are missing from this film" in said
    (line,) = json.loads(_auto_result_to_json(result, {}))["lost_shots"]
    assert line.startswith("3 of 16 shots are missing")
