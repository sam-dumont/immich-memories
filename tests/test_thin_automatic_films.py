"""Automation never sends a film that came out too thin; a person who asks for one gets it."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest

from immich_memories.analysis.runtime.smart_pipeline import PipelineResult
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.generation_request import GenerationRequest
from immich_memories.automation.models import AutoOutcome, ProcessResult
from immich_memories.automation.runner import MAX_CANDIDATES_PER_RUN, AutoRunner
from immich_memories.cli.auto_cmd import _auto_result_to_json, _print_auto_run_result
from immich_memories.cli.generate_options import automation_options
from immich_memories.cli.thin_film import stop_for_thin_cut
from immich_memories.config.loader import Config
from immich_memories.planning.auto_duration import DurationDecision, automatic_film_floor
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.models import RunMetadata

A_DAY = DateRange(datetime(2016, 6, 12), datetime(2016, 6, 12, 23, 59, 59))


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        immich={"url": "http://immich.test:2283", "api_key": "test-key"},
        cache={"database": str(tmp_path / "test.db"), "directory": str(tmp_path / "cache")},
    )


# ── how thin is thin ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("memory_type", "sized", "own_length", "floor"),
    [
        ("special_day", 47.0, 180.0, 30.0),
        ("special_day", 37.0, 180.0, 30.0),
        ("on_this_day", 45.0, 45.0, 19.0),
        ("monthly_highlights", 60.0, 60.0, 26.5),
        # A month of three pictures is sized to three pictures: its type still aims for a minute.
        ("monthly_highlights", 15.0, 60.0, 26.5),
        ("year_in_review", 600.0, 600.0, 30.0),  # a long film that came out shorter is a film
    ],
)
def test_the_content_floor_for_each_kind_of_automatic_film(memory_type, sized, own_length, floor):
    decision = DurationDecision(sized, "the material", editorial_seconds=own_length)

    assert automatic_film_floor(decision, memory_type=memory_type, title_seconds=7.0) == floor


# ── the child ────────────────────────────────────────────────────────────


def _cut(seconds: float, shots: int = 2) -> PipelineResult:
    return PipelineResult(
        selected_clips=[MagicMock() for _ in range(shots)],
        clip_segments={},
        errors=[],
        stats={"editorial_duration_realization": {"selected_content_seconds": seconds}},
    )


def _reach_the_cut(cut: PipelineResult, *argv: str) -> int:
    """What `generate` does at its cut, given the flags automation hands it."""
    from click.testing import CliRunner

    @click.command()
    @automation_options
    def generate(**_identity: object) -> None:
        stop_for_thin_cut(
            cut,
            decision=DurationDecision(47.0, "the material", editorial_seconds=180.0),
            memory_type="special_day",
            title_seconds=7.0,
            date_range=A_DAY,
        )
        click.echo("rendering")

    result = CliRunner().invoke(generate, list(argv))
    assert result.exit_code == 0, result.output
    return result.output


def test_a_two_shot_cut_automation_chose_is_declined_before_rendering(capsys):
    said = _reach_the_cut(_cut(9.0), "--decline-thin-film")

    assert "rendering" not in said


def test_the_same_cut_is_made_when_a_person_asks(capsys):
    assert "rendering" in _reach_the_cut(_cut(9.0))


@pytest.mark.parametrize("seconds", [19.5, 24.0, 29.99])
def test_an_automatic_special_day_needs_half_a_minute_of_pictures(seconds):
    cut = _cut(seconds, shots=6)
    assert "rendering" not in _reach_the_cut(cut, "--decline-thin-film")
    assert "rendering" in _reach_the_cut(cut)


def test_half_a_minute_of_pictures_is_enough_for_an_automatic_special_day():
    assert "rendering" in _reach_the_cut(_cut(30.0, shots=6), "--decline-thin-film")


# ── the night ────────────────────────────────────────────────────────────


def _candidate(day: int) -> MemoryCandidate:
    return MemoryCandidate(
        memory_type="special_day",
        category=CandidateCategory.EMERGENT_DAY,
        date_range_start=date(2016, 6, day),
        date_range_end=date(2016, 6, day),
        person_names=[],
        memory_key=f"special_day:2016-06-{day}:2016-06-{day}::10y",
        score=1.0,
        reason="10 years ago today",
        asset_count=15,
    )


THIN = (
    "Nothing worth a film in Jun 12, 2016 - Jun 12, 2016: the cut holds 2 shots and 9 s, "
    "an automatic film like this one needs 30 s"
)


class Child:
    """Stands in for `generate`: declines the days it is told are thin, films the others."""

    def __init__(self, runner: AutoRunner, films: Path, *, thin: tuple[int, ...]) -> None:
        self._runner, self._films, self._thin = runner, films, thin
        self.commands: list[list[str]] = []

    def __call__(self, argv: list[str]) -> ProcessResult:
        self.commands.append(argv)
        if int(argv[argv.index("--day") + 1][-2:]) in self._thin:
            return ProcessResult(0, THIN, "")
        flags = dict(arg[2:].split("=", 1) for arg in argv if arg.startswith("--") and "=" in arg)
        film = self._films / "film.mp4"
        film.write_bytes(b"film")
        now = datetime.now(tz=UTC)
        self._runner.db.save_run(
            RunMetadata(
                run_id="the-film",
                created_at=now,
                completed_at=now,
                status="completed",
                source="auto",
                memory_key=flags["memory-key"],
                memory_category=flags["memory-category"],
                automation_attempt_id=flags["automation-attempt-id"],
                output_path=str(film),
            )
        )
        return ProcessResult(0, "", "")


def _night(config: Config, tmp_path: Path, days: list[int], *, thin: tuple[int, ...], **run):
    runner = AutoRunner(config)
    child = Child(runner, tmp_path, thin=thin)
    runner.execute = child
    found = [_candidate(day) for day in days]
    # WHY: discovery reads a live Immich; the ranked list it hands over is what matters here.
    with patch.object(runner, "suggest", side_effect=lambda limit: found[:limit]):
        result = runner.run_one(force=True, **run)
    return runner, child, result


def test_a_thin_candidate_gives_its_night_to_the_next_one(config, tmp_path, capsys):
    runner, child, result = _night(config, tmp_path, [12, 13], thin=(12,))

    assert result.outcome is AutoOutcome.COMPLETED
    assert result.candidate.memory_key == _candidate(13).memory_key
    assert [tried.memory_key for tried in result.passed_over] == [_candidate(12).memory_key]
    assert "2 shots and 9 s" in result.passed_over[0].reason
    assert all("--decline-thin-film" in argv for argv in child.commands)
    _print_auto_run_result(result)
    assert "Passed over emergent_day" in capsys.readouterr().out.replace("\n", " ")
    assert "2 shots and 9 s" in _auto_result_to_json(result, {})


def test_the_day_passed_over_sits_out_and_status_says_why(config, tmp_path):
    runner, _child, _result = _night(config, tmp_path, [12, 13], thin=(12,))

    status = runner.status().to_dict()

    assert status["last_attempt"]["outcome"] == "completed"
    assert [row["memory_key"] for row in status["passed_over"]] == [_candidate(12).memory_key]
    assert "2 shots and 9 s" in status["passed_over"][0]["reason"]
    from immich_memories.automation.failure_backoff import drop_backed_off

    kept, skipped = drop_backed_off(
        [_candidate(12), _candidate(13)],
        runner.state.consecutive_failures_by_key(),
        datetime.now(tz=UTC),
    )
    assert [c.memory_key for c in kept] == [_candidate(13).memory_key]
    assert "2 shots and 9 s" in skipped[_candidate(12).memory_key]


def test_a_night_of_thin_candidates_tries_three_and_makes_no_film(config, tmp_path):
    runner, child, result = _night(
        config, tmp_path, [11, 12, 13, 14, 15], thin=(11, 12, 13, 14, 15)
    )

    assert len(child.commands) == MAX_CANDIDATES_PER_RUN == 3
    assert result.outcome is AutoOutcome.SKIPPED
    assert result.reason == "nothing worth a film: 3 candidates tried, each held too little"
    assert runner.db.list_runs(limit=5) == []


def test_every_try_of_a_forced_night_stays_out_of_the_schedule(config, tmp_path):
    runner, _child, _result = _night(config, tmp_path, [12, 13], thin=(12,))

    assert runner.state.get_last_daily_attempt() is None


def test_a_suggestion_somebody_picked_is_made_however_short(config, tmp_path):
    _runner, child, result = _night(
        config, tmp_path, [12, 13], thin=(), candidate_key=_candidate(12).memory_key
    )

    assert result.outcome is AutoOutcome.COMPLETED
    assert "--decline-thin-film" not in child.commands[0]


def test_the_flag_is_one_the_real_generate_command_takes():
    from immich_memories.cli import main

    argv = GenerationRequest.from_candidate(
        _candidate(12), upload=False, decline_thin=True
    ).to_argv()

    taken = {opt for param in main.commands["generate"].params for opt in param.opts}
    assert {arg.split("=")[0] for arg in argv if arg.startswith("--")} <= taken
