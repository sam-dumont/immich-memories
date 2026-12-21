"""The opening estimate charges only the work this run still owes (#3210).

A cold reference run measured preparation over pictures it had to prepare; a later run over
pictures the store already holds must not inherit that cost.
"""

from immich_memories.operations.cut_progress import StageClock, StageUpdate
from immich_memories.tracking.forecast_reference import stage_plan
from immich_memories.tracking.timing import Span, collecting

RENDER = {"download": 57.0, "assembly": 180.0, "music": 4.0, "check": 5.0, "upload": None}


def _cold_reference() -> list[Span]:
    """A run over 300 pictures that owed 300: 9 min preparing, 19 min selecting."""
    return [
        Span(1, "stage.analysis.cut.evidence", None, 0, 6, items=300, attributes={"owed": 300}),
        Span(2, "stage.analysis.previews", None, 6, 234, items=300, attributes={"owed": 300}),
        Span(3, "stage.analysis.captions", None, 240, 300, items=300, attributes={"owed": 300}),
        Span(4, "stage.selection.cut.event_packs", None, 540, 1140, items=300),
    ]


def _opening(plan, *, request: dict) -> dict:
    with collecting() as collected:
        collected.diagnostics["progress_request"] = request
        clock = StageClock(plan=plan, items=308, future=RENDER)
        return clock.measure(StageUpdate("cut.evidence", "analysis")).forecast


def _phase(forecast: dict, key: str) -> dict:
    return next(row for row in forecast["phases"] if row["key"] == key)


def test_a_fully_prepared_period_owes_no_preparation_time():
    plan = stage_plan(_cold_reference(), pictures=308, owed=0, model_reader=False)
    forecast = _opening(plan, request={"film": True})

    assert _phase(forecast, "analysis")["remaining_seconds"] == 0


def test_preparation_is_charged_per_picture_still_owed():
    plan = stage_plan(_cold_reference(), pictures=308, owed=150, model_reader=False)
    forecast = _opening(plan, request={"film": True})

    assert _phase(forecast, "analysis")["remaining_seconds"] == 270


def test_a_period_with_nothing_prepared_keeps_the_full_figure():
    plan = stage_plan(_cold_reference(), pictures=300, owed=300, model_reader=False)
    forecast = _opening(plan, request={"film": True})

    assert _phase(forecast, "analysis")["remaining_seconds"] == 540
    assert _phase(forecast, "selection")["remaining_seconds"] == 1140


def test_model_selection_is_unknown_rather_than_the_cold_runs_reading_bill():
    """Which readings and checks a model cut pays for is only known once it drafts its shots."""
    plan = stage_plan(_cold_reference(), pictures=308, owed=0, model_reader=True)
    forecast = _opening(plan, request={"film": True})

    assert _phase(forecast, "selection")["remaining_seconds"] is None
    assert forecast["unknown_phases"] == ["selection"]
    # What is left to estimate is the render alone, not the reference's 28 min.
    assert forecast["known_remaining_seconds"] == 246


def test_a_reference_recorded_before_owed_counts_is_unknown_not_full_cost():
    old = [Span(1, "stage.analysis.cut.evidence", None, 0, 540, items=300)]
    plan = stage_plan(old, pictures=308, owed=150, model_reader=False)
    forecast = _opening(plan, request={})

    assert _phase(forecast, "analysis")["remaining_seconds"] is None


def test_preparation_spans_record_what_the_run_owed():
    with collecting() as collected:
        clock = StageClock(items=308, owed=12)
        clock.measure(StageUpdate("previews", "analysis", 0, 308))
        clock.measure(StageUpdate("cut.cards", "selection"))
        clock.finish()

    analysis, selection = collected.spans
    assert analysis.attributes == {"owed": 12}
    assert selection.attributes == {}


def test_terminal_opens_with_about_the_render_time_for_a_prepared_period():
    from immich_memories.cli.forecast_display import forecast_lines

    reference = [
        *_cold_reference()[:3],
        Span(4, "stage.selection.cut.editing", None, 540, 5, items=300),
    ]
    plan = stage_plan(reference, pictures=300, owed=0, model_reader=False)
    lines = forecast_lines(_opening(plan, request={"film": True}))

    assert lines[0] == "About 5 min until the film is ready (measured estimate)"


def test_a_rerun_over_a_period_the_first_run_prepared_opens_without_its_preparation(tmp_path):
    """Two cuts through the store: the first owes 3 pictures, the second owes none."""
    from immich_memories.config.loader import Config
    from immich_memories.db import open_store
    from immich_memories.operations.editorial_attempt import EditorialAttempt
    from immich_memories.tracking.run_observations import observe_run

    store = open_store(Config())
    pictures = ["a", "b", "c"]

    def cut(directory, owed: int) -> dict:
        attempt = EditorialAttempt(
            directory, request={"requested_assets": pictures}, owed=owed, model_reader=False
        )
        with attempt:
            opening = attempt.stage(StageUpdate("previews", "analysis", 0, 3)).forecast
            attempt.stage(StageUpdate("cut.editing", "selection"))
            attempt.complete(selected=1)
        return opening

    for run, owed in enumerate((3, 0)):
        with observe_run(store, source="manual", capture_system=False):
            opening = cut(tmp_path / str(run), owed)

    assert _phase(opening, "analysis")["remaining_seconds"] == 0
    assert _phase(opening, "selection")["remaining_seconds"] is not None
