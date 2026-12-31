"""No film of a period that is not over, unless the person asking says so for that one film (#3185).

December is filmed from 3 January: a period's last day plus the settle days. Every entry point
refuses by default and names the override; automation can never use it, and nothing keeps it.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import click
import pytest

from immich_memories.automation.calendar_detectors import BirthdayDetector, MonthlyDetector
from immich_memories.automation.candidates import CandidateCategory, MemoryCandidate
from immich_memories.automation.generation_request import GenerationRequest
from immich_memories.cli.unfinished_period import check_unfinished_period
from immich_memories.config.loader import Config
from immich_memories.free_text.handoff import Film, refuse_unfinished
from immich_memories.free_text.linking import Reason, WhenLink
from immich_memories.timeperiod import calendar_year
from immich_memories.unfinished_period import (
    OVERRIDE_FLAG,
    SETTLE_DAYS,
    filmable_from,
    unfinished_until,
)
from immich_memories.web.brief import CutBrief
from immich_memories.web.job_routes import RenderOptions, cli_executable
from tests.test_cli_smoke import _invoke
from tests.web_api_fixtures import api_client, config_in, save_run

TODAY = date.today()
THIS_YEAR = TODAY.year
# Two years back is over whatever day the suite runs on, 1 January included.
OVER = THIS_YEAR - 2
REFUSED = {
    "label": "Year 2026",
    "ready_on": "2027-01-03",
    "start": "2026-01-01",
    "end": "2026-12-31",
}


class TestTheRule:
    def test_a_period_is_filmable_three_days_after_its_last_day(self):
        assert SETTLE_DAYS == 3
        assert filmable_from(date(2026, 12, 31)) == date(2027, 1, 3)

    @pytest.mark.parametrize(
        ("today", "ready"),
        [(date(2027, 1, 2), date(2027, 1, 3)), (date(2027, 1, 3), None)],
        ids=["2-january", "3-january"],
    )
    def test_december_is_filmed_a_few_days_into_january(self, today, ready):
        assert unfinished_until("monthly_highlights", [date(2026, 12, 31)], today) == ready

    @pytest.mark.parametrize("memory_type", ["on_this_day", "trip", "album", "special_day"])
    def test_a_window_the_film_does_not_choose_is_not_a_period(self, memory_type):
        assert unfinished_until(memory_type, [date(2026, 12, 31)], date(2026, 12, 20)) is None


def _configured() -> Config:
    config = Config()
    config.immich.url = "http://immich:2283"
    config.immich.api_key = "test-key"
    return config


def _generate(args: list[str]):
    """`generate` with Immich, the fetch and the cut replaced; returns the result and the fetch."""
    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.get_photos_for_date_range.return_value = []
    # WHY: SyncImmichClient is the Immich HTTP client; fetch_media its read; the run the cut.
    with (
        patch("immich_memories.api.immich.SyncImmichClient", return_value=client),
        patch(
            "immich_memories.cli.generate.fetch_media",
            return_value=([MagicMock(duration_seconds=10.0)], []),
        ) as fetch,
        patch(
            "immich_memories.cli.generate.run_pipeline_and_generate",
            return_value=(Path("dry-run-plan.mp4"), False, None),
        ),
    ):
        return _invoke(["generate", *args, "--dry-run"], config=_configured()), fetch


class TestTheCommandLine:
    @pytest.mark.parametrize(
        "args",
        [
            ["--year", str(THIS_YEAR)],
            ["--year", str(THIS_YEAR), "--month", str(TODAY.month)],
            ["--memory-type", "person_spotlight", "--person", "Riley", "--year", str(THIS_YEAR)],
            ["--start", TODAY.isoformat(), "--end", (TODAY + timedelta(days=40)).isoformat()],
            ["--start", TODAY.isoformat(), "--period", "1m"],
        ],
        ids=["this-year", "this-month", "a-person-this-year", "an-end-ahead", "a-period-ahead"],
    )
    @pytest.mark.feature("scope.unfinished-period")
    def test_a_period_not_over_is_refused_and_the_override_named(self, args):
        result, fetch = _generate(args)

        assert result.exit_code == 2
        assert OVERRIDE_FLAG in result.output
        assert "is not over yet: its film can be made from" in result.output
        fetch.assert_not_called()

    @pytest.mark.feature("scope.unfinished-period")
    def test_the_override_makes_this_one_film_and_says_so(self):
        result, fetch = _generate(["--year", str(THIS_YEAR), OVERRIDE_FLAG])

        assert result.exit_code == 0, result.output
        assert "making it anyway" in result.output
        fetch.assert_called_once()

    @pytest.mark.parametrize(
        "args",
        [["--year", str(OVER)], ["--memory-type", "on_this_day"]],
        ids=["a-year-that-is-over", "on-this-day"],
    )
    def test_a_finished_period_and_on_this_day_still_run(self, args):
        result, _fetch = _generate(args)

        assert result.exit_code == 0, result.output

    def test_automation_cannot_set_the_override(self):
        result, fetch = _generate(["--year", str(OVER), "--source", "auto", OVERRIDE_FLAG])

        assert result.exit_code == 2
        assert "automation never sets it" in result.output
        fetch.assert_not_called()

    def test_no_environment_variable_turns_it_on(self, monkeypatch):
        for name in (
            "ALLOW_UNFINISHED_PERIOD",
            "IMMICH_MEMORIES_ALLOW_UNFINISHED_PERIOD",
            "IMMICH_MEMORIES_GENERATE_ALLOW_UNFINISHED_PERIOD",
        ):
            monkeypatch.setenv(name, "1")

        result, _fetch = _generate(["--year", str(THIS_YEAR)])

        assert result.exit_code == 2

    def test_no_config_key_holds_it(self):
        schema = json.dumps(Config.model_json_schema())

        assert "unfinished" not in schema

    def test_the_refusal_reaches_a_watching_page(self, tmp_path):
        progress = tmp_path / "progress.json"

        with pytest.raises(click.UsageError):
            check_unfinished_period(
                "year_in_review", [calendar_year(THIS_YEAR)], allowed=False, progress_file=progress
            )

        refused = json.loads(progress.read_text())["unfinished_period"]
        assert refused == {
            "label": f"Year {THIS_YEAR}",
            "ready_on": filmable_from(date(THIS_YEAR, 12, 31)).isoformat(),
            # The dates themselves, for a page to write in its own language.
            "start": f"{THIS_YEAR}-01-01",
            "end": f"{THIS_YEAR}-12-31",
        }

    def test_an_allowed_film_is_recorded_as_made_early(self):
        record = check_unfinished_period("year_in_review", [calendar_year(THIS_YEAR)], allowed=True)

        assert OVERRIDE_FLAG in record["unfinished_period"]


class TestAutomation:
    @pytest.mark.parametrize("end", [date(2026, 11, 30), date(2026, 12, 31)])
    def test_last_month_waits_for_its_settle_days(self, end):
        assets = {end.strftime("%Y-%m"): 40}
        # WHY: the detector reads nothing from the config it is handed.
        config = MagicMock()

        def after(days):
            return MonthlyDetector().detect(assets, [], set(), config, end + timedelta(days=days))

        assert after(1) == []
        assert after(2) == []
        assert [c.date_range_end for c in after(3)] == [end]

    def test_a_birthday_waits_for_its_settle_days(self):
        # WHY: a person row from Immich, only its name, id and birth date are read.
        person = MagicMock(id="kid", birth_date=date(2015, 3, 10), thumbnail_path="/t.jpg")
        person.name = "Kid"

        def proposed(today):
            return BirthdayDetector().detect(
                {}, [person], set(), MagicMock(), today, person_asset_counts={"kid": 75}
            )

        assert proposed(date(2026, 3, 12)) == []
        assert len(proposed(date(2026, 3, 13))) == 1

    def test_a_candidate_s_command_never_carries_the_override(self):
        candidate = MemoryCandidate(
            memory_type="year_in_review",
            category=CandidateCategory.YEAR_IN_REVIEW,
            date_range_start=date(OVER, 1, 1),
            date_range_end=date(OVER, 12, 31),
            memory_key=f"year_in_review:{OVER}-01-01:{OVER}-12-31:",
            score=0.8,
            reason="a year",
            person_names=[],
            asset_count=100,
        )

        argv = GenerationRequest.from_candidate(candidate, upload=False).to_argv()

        assert OVERRIDE_FLAG not in argv
        assert "--source=auto" in argv


def _ask(end: date | None, route="pool"):
    film = Film(route, Reason("", "the pool is the film's whole reach", "12 pictures"))
    when = WhenLink(date(THIS_YEAR, 1, 1), end)
    return film, SimpleNamespace(translation=SimpleNamespace(when=when))


class TestAsk:
    def test_a_request_for_this_year_is_no_film_and_says_when(self):
        film, ask = _ask(date(THIS_YEAR, 12, 31))

        refused = refuse_unfinished(film, ask, today=TODAY, allowed=False)

        assert refused.route == "none"
        assert OVERRIDE_FLAG in refused.reason.outcome
        assert filmable_from(date(THIS_YEAR, 12, 31)).isoformat() in refused.reason.outcome

    def test_the_override_keeps_the_film_and_its_trace_says_so(self):
        film, ask = _ask(date(THIS_YEAR, 12, 31))

        allowed = refuse_unfinished(film, ask, today=TODAY, allowed=True)

        assert allowed.route == "pool"
        assert OVERRIDE_FLAG in allowed.reason.rule

    def test_a_request_with_no_end_or_one_that_is_over_is_untouched(self):
        for end in (None, date(OVER, 12, 31)):
            film, ask = _ask(end)
            assert refuse_unfinished(film, ask, today=TODAY, allowed=False) is film


@pytest.fixture
def web(tmp_path):
    """The web API, with a CLI that refuses the way `generate` and `runs render` do."""
    config = config_in(tmp_path)
    save_run(config, "20260927_090000_beef")
    recorder = tmp_path / "argv.json"
    fake = tmp_path / "immich-memories"
    fake.write_text(
        f"#!{sys.executable}\nimport json, os, sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\n"
        f"open({str(recorder)!r}, 'w').write(json.dumps(args))\n"
        "if '--allow-unfinished-period' in args:\n    sys.exit(0)\n"
        "if '--output' in args:\n"
        "    out = Path(args[args.index('--output') + 1])\n"
        "    target = out.parent / 'progress' / out.with_suffix('.preparing.json').name\n"
        "else:\n    target = Path(args[args.index('--progress-file') + 1])\n"
        "target.parent.mkdir(parents=True, exist_ok=True)\n"
        "target.write_text(json.dumps({'unfinished_period': "
        f"{REFUSED}}}))\n"
        "sys.exit(2)\n"
    )
    fake.chmod(0o755)
    client = api_client(config)
    # WHY: the real CLI child needs Immich; these checks are about what the web asks it.
    client.app.dependency_overrides[cli_executable] = lambda: str(fake)
    client.recorded = recorder
    return client


def _finished(client, job_id):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    pytest.fail("job never finished")


class TestTheWeb:
    def test_a_refused_cut_tells_the_page_which_period_and_when(self, web):
        started = web.post("/api/v1/cuts", json={"year": 2026})

        job = _finished(web, started.json()["id"])

        assert job["status"] == "failed"
        assert job["unfinished_period"] == REFUSED
        assert OVERRIDE_FLAG not in json.loads(web.recorded.read_text())

    def test_the_box_sends_the_override_for_that_cut_only(self, web):
        started = web.post("/api/v1/cuts", json={"year": 2026, "allow_unfinished_period": True})

        job = _finished(web, started.json()["id"])

        assert job["status"] == "succeeded"
        assert job["unfinished_period"] is None
        assert OVERRIDE_FLAG in json.loads(web.recorded.read_text())

    def test_a_refused_render_offers_it_again(self, web):
        started = web.post("/api/v1/runs/20260927_090000_beef/renders", json={})

        job = _finished(web, started.json()["id"])

        assert job["unfinished_period"] == REFUSED

    def test_nothing_turns_it_on_unasked(self):
        assert CutBrief().allow_unfinished_period is False
        assert OVERRIDE_FLAG not in CutBrief(year=2026).flags()
        assert OVERRIDE_FLAG in CutBrief(year=2026, allow_unfinished_period=True).flags()
        assert OVERRIDE_FLAG not in RenderOptions().flags()
        assert OVERRIDE_FLAG in RenderOptions(allow_unfinished_period=True).flags()


@pytest.mark.feature("scope.unfinished-period")
def test_a_re_render_asks_again(tmp_path):
    """A run made with the override does not hand it to its next render."""
    from click.testing import CliRunner

    from immich_memories.cli import main

    run = SimpleNamespace(
        memory_type="year_in_review",
        date_range_start=date(THIS_YEAR, 1, 1),
        date_range_end=date(THIS_YEAR, 12, 31),
        created_at=MagicMock(),
    )
    db = MagicMock()
    db.get_run.return_value = run
    # WHY: the config file, the run store and the saved cut's folder are the boundaries here.
    with (
        patch("immich_memories.cli.init_config_dir"),
        patch("immich_memories.cli.get_config", return_value=_configured()),
        patch("immich_memories.config.get_config", return_value=_configured()),
        patch("immich_memories.tracking.RunDatabase", return_value=db),
        patch("immich_memories.db.open_store"),
        patch(
            "immich_memories.cli.runs_render.resolve_attempt",
            return_value=("run-1", tmp_path),
        ),
        patch("immich_memories.cli.runs_render.render_saved_cut") as render,
    ):
        result = CliRunner().invoke(main, ["runs", "render", "run-1"])

    assert result.exit_code == 2, result.output
    assert OVERRIDE_FLAG in result.output
    render.assert_not_called()
