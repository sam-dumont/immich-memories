"""After the nightly film, the run keeps preparing the library until its window closes (#3175).

Newest unprepared pictures first, then back in time; it stops at the deadline, at a film
somebody starts, or at a model service that stops answering, and the next run resumes from
what the store says is still unprepared.
"""

from __future__ import annotations

from datetime import timedelta
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from immich_memories.analysis.preparation.detectors import MARQO_HEAD
from immich_memories.automation import library_fill
from immich_memories.automation.library_fill import (
    FillEnd,
    FillPorts,
    LibraryFill,
    fill_library,
    last_fill,
    manual_work_running,
)
from immich_memories.automation.month_readings import MonthReading
from immich_memories.db import open_store
from immich_memories.store.editorial_preparation import heads_missing_for
from tests.annotation_rows import annotation_store
from tests.library_fill_fakes import (
    START,
    Clock,
    Preparation,
    immich,
    library,
    metadata_only,
    models_tier,
    picture,
    ports,
)

MONTHS = {"2026-10": 3, "2026-11": 3, "2026-12": 3}


def _fill(pictures, preparation, clock, *, hours=4.0, busy=lambda: False, **overrides):
    config = metadata_only()
    return LibraryFill(
        immich(pictures),
        config,
        annotation_store(),
        deadline=START + timedelta(hours=hours),
        busy=busy,
        clock=clock,
        ports=ports(pictures, preparation, **overrides),
    ).run()


@pytest.fixture
def small_batches(monkeypatch):
    monkeypatch.setattr(library_fill, "BATCH", 2)


class TestOrder:
    @pytest.mark.feature("prepare.library")
    def test_newest_month_first_then_back_in_time_newest_picture_first(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock()
        preparation = Preparation(annotation_store(), clock)

        report = _fill(pictures, preparation, clock)

        assert preparation.asked == [
            "2026-12-02", "2026-12-01", "2026-12-00",
            "2026-11-02", "2026-11-01", "2026-11-00",
            "2026-10-02", "2026-10-01", "2026-10-00",
        ]  # fmt: skip
        assert report.ended is FillEnd.DONE
        assert (report.prepared, report.remaining) == (9, 0)

    def test_pictures_a_film_already_prepared_are_skipped(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock()
        preparation = Preparation(annotation_store(), clock)
        preparation(None, metadata_only(), [p for p in pictures if p.id.startswith("2026-11")])
        preparation.asked.clear()

        _fill(pictures, preparation, clock)

        assert not any(asset_id.startswith("2026-11") for asset_id in preparation.asked)


class TestDeadline:
    def test_it_stops_at_the_deadline_with_what_it_prepared_banked(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock(per_pass=timedelta(hours=1))
        preparation = Preparation(annotation_store(), clock)

        report = _fill(pictures, preparation, clock, hours=2.5)

        # A pass per two pictures of a month; three start before 2.5 h, the fourth would not.
        assert preparation.asked == [
            "2026-12-02",
            "2026-12-01",
            "2026-12-00",
            "2026-11-02",
            "2026-11-01",
        ]
        assert report.ended is FillEnd.DEADLINE
        assert (report.prepared, report.remaining) == (5, 4)
        assert report.reached == "2026-11"

    def test_the_next_run_resumes_from_the_oldest_pictures_left(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock(per_pass=timedelta(hours=1))
        first = Preparation(annotation_store(), clock)
        _fill(pictures, first, clock, hours=2.5)

        night_two = Clock(START, per_pass=timedelta(hours=1))
        second = Preparation(annotation_store(), night_two)
        report = _fill(pictures, second, night_two, hours=2.5)

        assert second.asked == ["2026-11-00", "2026-10-02", "2026-10-01", "2026-10-00"]
        assert not set(first.asked) & set(second.asked)
        assert (report.ended, report.remaining) == (FillEnd.DONE, 0)


class TestAFilmSomebodyStartsWins:
    def test_the_fill_ends_when_a_film_starts(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock(per_pass=timedelta(minutes=1))
        preparation = Preparation(annotation_store(), clock)
        answers = iter([False, True])

        report = _fill(pictures, preparation, clock, busy=lambda: next(answers))

        assert report.ended is FillEnd.YIELDED
        assert preparation.asked == ["2026-12-02", "2026-12-01"]
        assert report.prepared == 2

    def test_a_live_run_somebody_started_counts_as_a_film(self):
        from immich_memories.tracking.run_tracker import RunTracker

        store = annotation_store()
        tracker = RunTracker(store=store, capture_system=False)
        # The lease is per open file: this process holding it is "elsewhere" to the probe.
        tracker.start_run(source="manual")
        try:
            assert manual_work_running(store, lambda: False)
        finally:
            tracker.release_run()
        assert not manual_work_running(store, lambda: False)

    def test_an_automation_run_somebody_triggered_counts_as_a_film(self):
        assert manual_work_running(annotation_store(), lambda: True)


class TestAModelServiceThatIsDown:
    def test_a_pass_that_prepared_nothing_ends_the_fill(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock()
        preparation = Preparation(annotation_store(), clock, down=True)

        report = _fill(pictures, preparation, clock)

        assert report.ended is FillEnd.ENDPOINT
        assert len(preparation.asked) == 2
        assert (report.prepared, report.remaining) == (0, 9)

    def test_an_unreachable_caption_service_ends_it_before_any_pass(self, small_batches):
        from immich_memories.preflight import CheckResult, CheckStatus

        pictures = library(MONTHS)
        clock = Clock()
        preparation = Preparation(annotation_store(), clock)
        down = CheckResult(name="Captions", status=CheckStatus.ERROR, message="refused")

        # WHY: the caption server's /models probe, an HTTP call.
        with patch("immich_memories.preflight.check_caption_endpoint", return_value=down):
            report = _fill(pictures, preparation, clock)

        assert report.ended is FillEnd.ENDPOINT
        assert preparation.asked == []

    def test_a_text_model_that_reads_nothing_ends_it(self, small_batches):
        pictures = library({"2026-12": 2})
        clock = Clock()
        preparation = Preparation(annotation_store(), clock)
        config = metadata_only()
        config.editorial.reader = "auto"
        config.llm.model = "a-text-model"
        asked: list[str] = []

        def unread(_client, _config, month: str, _left_out) -> MonthReading:
            asked.append(month)
            return MonthReading.DOWN

        report = LibraryFill(
            immich(pictures),
            config,
            annotation_store(),
            deadline=START + timedelta(hours=1),
            busy=lambda: False,
            clock=clock,
            ports=ports(pictures, preparation, bank_readings=unread),
        ).run()

        assert asked == ["2026-12"]
        assert report.ended is FillEnd.ENDPOINT
        assert (report.readings, report.readings_remaining) == (0, 1)


class TestReadings:
    def test_a_prepared_month_gets_its_readings_newest_first(self):
        pictures = library({"2026-11": 1, "2026-12": 1})
        clock = Clock()
        config = metadata_only()
        config.editorial.reader = "auto"
        config.llm.model = "a-text-model"
        read: list[str] = []

        report = LibraryFill(
            immich(pictures),
            config,
            annotation_store(),
            deadline=START + timedelta(hours=1),
            busy=lambda: False,
            clock=clock,
            ports=ports(
                pictures,
                Preparation(annotation_store(), clock),
                bank_readings=lambda _c, _cfg, month, _out: (
                    read.append(month) or MonthReading.BANKED
                ),
            ),
        ).run()

        assert read == ["2026-12", "2026-11"]
        assert (report.readings, report.readings_remaining) == (2, 0)


class TestTheReport:
    def test_it_is_kept_for_status_and_says_what_was_done(self, small_batches):
        pictures = library(MONTHS)
        clock = Clock(per_pass=timedelta(hours=1))
        preparation = Preparation(annotation_store(), clock)

        # WHY: the Immich server; the fake is autospecced from the real client.
        with patch(
            "immich_memories.api.accounts.SyncImmichClient",
            return_value=immich(pictures),
        ):
            report = fill_library(
                metadata_only(),
                deadline=START + timedelta(hours=2.5),
                busy=lambda: False,
                clock=clock,
                ports=ports(pictures, preparation),
            )

        assert last_fill(open_store()) == report
        assert report.line() == (
            "Library preparation: 5 pictures prepared, 4 left "
            "(stopped at the deadline, back to 2026-11)"
        )

    def test_an_error_ends_the_fill_without_raising(self):
        def broken(*_args):
            raise RuntimeError("secret-looking text")

        # WHY: the Immich server; the fake is autospecced from the real client.
        with patch(
            "immich_memories.api.accounts.SyncImmichClient",
            return_value=immich(library(MONTHS)),
        ):
            report = fill_library(
                metadata_only(),
                deadline=START + timedelta(hours=1),
                busy=lambda: False,
                clock=Clock(),
                ports=FillPorts(survey=broken),
            )

        assert report.ended is FillEnd.ERROR
        assert report.remaining is None


class TestAfterTheScheduledFilm:
    """The fill follows the day's film, in the same run, and never paces anything."""

    @pytest.fixture
    def child(self, tmp_path: Path):
        from tests.auto_library_fake import FakeGenerateChild

        recorder = FakeGenerateChild(tmp_path / "films")
        # WHY: the `generate` child process; the stand-in records a finished film in the store.
        with patch("immich_memories.automation.runner._execute_generate", recorder):
            yield recorder

    def _runner(self, tmp_path: Path, fills: list):
        from immich_memories.automation.runner import AutoRunner
        from tests.auto_library_fake import load_config_file

        config = load_config_file(tmp_path)

        def fill(config, *, deadline, busy):
            fills.append((deadline, busy()))
            return library_fill.FillReport(
                started_at=START,
                finished_at=START,
                deadline=deadline,
                ended=FillEnd.DONE,
                prepared=5,
                remaining=0,
            )

        return config, partial(AutoRunner, config, fill=fill)

    def test_the_scheduled_run_fills_until_its_window_closes(self, tmp_path, child):
        from tests.auto_library_fake import immich_serving, library_with_last_month

        fills: list = []
        config, runner = self._runner(tmp_path, fills)
        with immich_serving(library_with_last_month()):
            started = runner().start_one()
            result = started.execute()

        assert result.outcome.value == "completed"
        assert fills == [(started.attempt.started_at + timedelta(hours=4), False)]
        assert result.library_fill is not None and result.library_fill.prepared == 5

    def test_the_fill_leaves_the_cooldown_to_the_film(self, tmp_path, child):
        from immich_memories.automation.runner import AutoRunner
        from immich_memories.tracking.run_database import RunDatabase
        from tests.auto_library_fake import immich_serving, library_with_last_month

        config, _runner = self._runner(tmp_path, [])
        config.editorial.preparation = metadata_only().editorial.preparation
        pictures = library({"2026-12": 2})
        clock = Clock()
        real_fill = partial(
            fill_library, clock=clock, ports=ports(pictures, Preparation(open_store(config), clock))
        )
        client = library_with_last_month()
        client.get_available_years.return_value = [2026]
        client.get_asset_faces.return_value = []
        with immich_serving(client):
            made = AutoRunner(config, fill=real_fill).run_one()

        assert made.library_fill is not None and made.library_fill.prepared == 2

        database = RunDatabase(open_store(config))
        paced = database.last_pacing_auto_run()
        assert paced is not None and paced.run_id == "child-run-1"
        assert [run.run_id for run in database.list_runs()] == ["child-run-1"]

    def test_forced_films_and_dry_runs_are_not_followed_by_a_fill(self, tmp_path, child):
        from tests.auto_library_fake import immich_serving, library_with_last_month

        fills: list = []
        _config, runner = self._runner(tmp_path, fills)
        with immich_serving(library_with_last_month()):
            runner().run_one(force=True)
            runner().run_one(dry_run=True)

        assert fills == []

    def test_a_cooldown_skip_is_not_followed_by_a_fill(self, tmp_path, child):
        from tests.auto_library_fake import immich_serving, library_with_last_month

        fills: list = []
        _config, runner = self._runner(tmp_path, fills)
        with immich_serving(library_with_last_month()):
            runner().run_one()
            skipped = runner().run_one()

        assert skipped.reason == "cooldown active"
        assert len(fills) == 1

    def test_status_and_the_run_line_show_the_last_fill(self, tmp_path, child):
        from immich_memories.automation.runner import AutoRunner
        from immich_memories.cli.auto_cmd import _auto_result_to_json, _print_auto_run_result
        from tests.auto_library_fake import immich_serving, library_with_last_month

        fills: list = []
        config, runner = self._runner(tmp_path, fills)
        with immich_serving(library_with_last_month()):
            result = runner().run_one()
        assert result.library_fill is not None
        library_fill.remember_fill(open_store(config), result.library_fill)

        status = AutoRunner(config).status().to_dict()
        assert status["library_fill"]["prepared"] == 5
        assert '"library_fill": {' in _auto_result_to_json(result, {})
        # WHY: the terminal; this reads the line the command prints.
        with patch("immich_memories.cli.auto_cmd.print_info") as printed:
            _print_auto_run_result(result)
        assert any("5 pictures prepared" in call.args[0] for call in printed.call_args_list)


class TestPrepareLibrary:
    """`prepare --library` runs the same fill once, by hand: no film, no upload."""

    def _invoke(self, args: list[str], config, fill):
        from click.testing import CliRunner

        from immich_memories.cli import main

        # WHY: the config home, the config file and the fill, each named below.
        with (
            # WHY: init_config_dir would create ~/.immich-memories on the real home.
            patch("immich_memories.cli.init_config_dir"),
            # WHY: get_config would read the developer's own config file.
            patch("immich_memories.cli.get_config", return_value=config),
            # WHY: the fill itself, covered above; this is about the command around it.
            patch("immich_memories.automation.library_fill.fill_library", side_effect=fill),
        ):
            return CliRunner().invoke(main, ["prepare", *args], catch_exceptions=False)

    @pytest.mark.feature("prepare.library")
    def test_it_fills_until_the_hours_given_and_says_what_it_did(self):
        from datetime import UTC, datetime

        asked = []

        def fill(config, *, deadline, busy):
            asked.append((deadline - datetime.now(tz=UTC), busy()))
            return library_fill.FillReport(START, START, deadline, FillEnd.DEADLINE, 12, 30)

        result = self._invoke(["--library", "--hours", "1.5"], metadata_only(), fill)

        assert result.exit_code == 0, result.output
        [(left, busy)] = asked
        assert timedelta(hours=1.4) < left <= timedelta(hours=1.5)
        assert busy is False
        assert "12 pictures prepared, 30 left" in result.output

    def test_a_service_that_is_down_fails_the_command(self):
        def fill(config, *, deadline, busy):
            return library_fill.FillReport(START, START, deadline, FillEnd.ENDPOINT, 0, 9)

        result = self._invoke(["--library"], metadata_only(), fill)

        assert result.exit_code == 1

    @pytest.mark.parametrize(
        "args",
        [["--library", "--year", "2024"], ["--year", "2024", "--hours", "2"]],
    )
    def test_dates_and_hours_do_not_mix_with_the_wrong_mode(self, args):
        result = self._invoke(args, metadata_only(), _never)

        assert result.exit_code == 2

    def test_no_window_configured_needs_hours(self):
        config = metadata_only()
        config.automation.prepare_hours = 0

        result = self._invoke(["--library"], config, _never)

        assert result.exit_code == 2
        assert "--hours" in result.output


def _never(*_args, **_kwargs):
    raise AssertionError("the fill must not start")


def test_a_picture_immich_will_not_serve_does_not_end_the_fill(small_batches):
    from immich_memories.analysis.preparation.acquire import PreparationResult

    pictures = library({"2026-11": 2, "2026-12": 1})
    clock = Clock()
    store = annotation_store()
    banks = Preparation(store, clock)

    def prepare(client, config, assets):
        lone = [a for a in assets if a.id == "2026-12-00"]
        if not lone:
            return banks(client, config, assets)
        banks.asked.append("2026-12-00")
        return PreparationResult(
            requested=1,
            missing_by_producer={"pixel": ("2026-12-00",)},
            failures={},
            unservable_sources={"2026-12-00": "not served"},
        )

    report = _fill(pictures, prepare, clock)

    assert banks.asked == ["2026-12-00", "2026-11-01", "2026-11-00"]
    assert (report.ended, report.prepared, report.remaining) == (FillEnd.DONE, 2, 0)
    assert report.unreadable == 1
    assert report.line() == (
        "Library preparation: 2 pictures prepared, 0 left, 1 can't be read "
        "(went through the whole library)"
    )


class TestLivePhotoClips:
    """A Live Photo's attached clip is read overnight like any other owed fact (#3204)."""

    def _library(self):
        taken = START - timedelta(days=30)
        return [
            picture("still-live", taken, clip="clip-live"),
            picture("still-plain", taken + timedelta(hours=1)),
        ]

    def _prepared_but_its_clip(self, pictures, clock):
        """What a film leaves behind: every still prepared, the attached clip never read."""
        store = annotation_store()
        Preparation(store, clock, reads_clips=False)(None, models_tier(), pictures)
        library_fill._read_faces(immich(pictures), store, [p.id for p in pictures], 1)
        return store

    def _fill(self, pictures, store, clock, prepare):
        return LibraryFill(
            immich(pictures),
            models_tier(),
            store,
            deadline=START + timedelta(hours=4),
            busy=lambda: False,
            clock=clock,
            ports=ports(pictures, prepare),
        ).run()

    @pytest.mark.feature("prepare.library")
    def test_a_live_photo_whose_clip_nobody_read_is_prepared_and_counted(self):
        pictures = self._library()
        clock = Clock()
        store = self._prepared_but_its_clip(pictures, clock)
        preparation = Preparation(store, clock)

        report = self._fill(pictures, store, clock, preparation)

        assert preparation.asked == ["still-live"]
        assert (report.ended, report.prepared, report.remaining) == (FillEnd.DONE, 1, 0)
        version = models_tier().editorial.active_head_versions[MARQO_HEAD]
        assert not heads_missing_for(store, ["clip-live"], MARQO_HEAD, version)

    def test_a_clip_immich_will_not_serve_is_counted_apart_without_ending_the_fill(self):
        from immich_memories.analysis.preparation.acquire import PreparationResult

        pictures = self._library()
        clock = Clock()
        store = self._prepared_but_its_clip(pictures, clock)

        def refused(_client, _config, assets):
            return PreparationResult(
                requested=len(assets),
                missing_by_producer={},
                failures={"clip_companion:clip-live": "not served"},
            )

        report = self._fill(pictures, store, clock, refused)

        assert (report.ended, report.prepared, report.remaining) == (FillEnd.DONE, 0, 0)
        assert report.unreadable == 1
