"""The length of a film the app sized comes from its actual cut."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.operations.storyboard import read_storyboard
from immich_memories.planning.auto_duration import (
    DURATION_FROM_DURATION_FLAG,
    DURATION_FROM_MATERIAL,
    DURATION_FROM_PRESET,
    DURATION_FROM_SHORT_FORM,
)
from immich_memories.processing.editorial_timing import (
    build_editorial_timing_policy,
    prepare_certified_timeline,
    read_editorial_timeline,
)
from immich_memories.processing.render_inputs import RENDER_INPUTS_FILE, read_render_inputs
from tests.test_editorial_selected_preparation import _film
from tests.test_editorial_source_route import photo


def _short_cut(folder, source, count=5):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    pictures = [photo(f"picture-{n:02}", at=first + timedelta(days=n)) for n in range(count)]
    for picture in pictures:
        picture.is_favorite = True
    policy = build_editorial_timing_policy(
        config=Config(), target_seconds=60, memory_type="monthly_highlights"
    )
    _film(folder, pictures, tier="basic", render_timing=policy, duration_source=source)
    [saved] = folder.glob(f"artifacts/**/{RENDER_INPUTS_FILE}")
    return saved.parent


@pytest.mark.parametrize("effects", ["off", "heavy"])
@pytest.mark.parametrize("source", [DURATION_FROM_MATERIAL, DURATION_FROM_PRESET])
def test_a_short_cut_sets_the_automatic_length_and_still_renders(
    tmp_path, monkeypatch, effects, source
):
    from immich_memories.cli._pipeline_runner import _final_duration

    monkeypatch.setenv("IMMICH_MEMORIES_EFFECTS__LEVEL", effects)
    attempt = _short_cut(tmp_path, source)
    inputs = read_render_inputs(attempt)
    plan = json.loads((attempt / "plan.private.json").read_text())
    board = read_storyboard(attempt)
    assert inputs and board and 0 < board.film_seconds < 40
    timeline = read_editorial_timeline(inputs.binding)
    assert timeline.target_duration == pytest.approx(board.film_seconds)
    assert inputs.binding == plan["render_timing"]
    assert plan["target_seconds"] == timeline.target_duration
    assert plan["duration_realization"]["requested_seconds"] == 60
    assert len({s.asset_id for s in board.shots}) == len(board.shots) == 5
    params = GenerationParams(
        config=Config(),
        clips=list(inputs.clips),
        output_path=tmp_path / "out.mp4",
        target_duration_seconds=_final_duration(
            Config(), 60, timeline, plan["duration_realization"]
        ),
        timeline_plan=timeline,
        transition=inputs.binding["policy"]["transition"],
        transition_duration=inputs.binding["policy"]["transition_duration"],
        memory_type="monthly_highlights",
        editorial_render_timing=inputs.binding,
    )
    prepare_certified_timeline(params)


@pytest.mark.parametrize("source", [DURATION_FROM_SHORT_FORM, DURATION_FROM_DURATION_FLAG])
def test_the_same_cut_keeps_a_length_someone_asked_for(tmp_path, source):
    inputs = read_render_inputs(_short_cut(tmp_path, source))
    assert inputs and read_editorial_timeline(inputs.binding).target_duration == 60


def test_automatic_runner_keeps_its_floor_after_selection(tmp_path):
    from tests.test_thin_automatic_films import _cut, _reach_the_cut

    attempt = _short_cut(tmp_path, DURATION_FROM_MATERIAL, count=3)
    record = json.loads((attempt / "plan.private.json").read_text())["duration_realization"]
    cut = _cut(record["selected_content_seconds"], shots=3)
    cut.stats["editorial_duration_realization"] = record
    assert record["settled_seconds"] < record["requested_seconds"]
    assert "rendering" not in _reach_the_cut(cut, "--decline-thin-film")
    assert "rendering" in _reach_the_cut(cut)


def test_no_render_counts_shared_screens_once_and_includes_effects(tmp_path, capsys):
    from unittest.mock import MagicMock

    from immich_memories.cli._pipeline_runner import _finish_without_rendering
    from immich_memories.processing.output_canvas import OutputCanvas
    from immich_memories.processing.timeline_budget import TimelinePlan
    from tests.test_editorial_source_route_surfaces import _WINDOW, _config, _finished_selection

    result = _finished_selection()
    result.stats["editorial_duration_realization"] = {
        "selected_content_seconds": 7.5,
        "settled_seconds": 17.5,
    }
    _finish_without_rendering(
        pipeline_result=result,
        timeline_plan=TimelinePlan(17.5, 10.5, 7, 4, 3, 0, 0),
        assets=[],
        photo_assets=[],
        config=_config(tmp_path),
        output_canvas=OutputCanvas(1920, 1080, "landscape"),
        output_path=tmp_path / "film.mp4",
        memory_type="monthly_highlights",
        date_range=_WINDOW,
        should_upload=False,
        album_name=None,
        music=None,
        no_music=True,
        progress=MagicMock(),
        task=None,
        title="Month",
        subtitle=None,
        cut_run={},
    )
    said = capsys.readouterr().out
    assert "Estimated content duration: 7.5s" in said
    assert "Estimated final duration: 17.5s" in said


@pytest.mark.usefixtures("effects_on")
def test_a_wall_extends_the_preview_without_spending_the_cuts_time(tmp_path, monkeypatch):
    from immich_memories.analysis.dynamic.saved import read_dynamic_plan
    from immich_memories.planning.memory_length import LONGEST_FILM_SECONDS
    from tests.test_extra_pictures_in_plan import Asking, made

    folder, *_ = made(
        tmp_path, monkeypatch, "basic", Asking, duration_source=DURATION_FROM_MATERIAL
    )
    inputs = read_render_inputs(folder)
    effects = read_dynamic_plan(folder)
    preview = read_storyboard(folder)
    assert inputs and effects and preview
    target = read_editorial_timeline(inputs.binding).target_duration
    plan = json.loads((folder / "plan.private.json").read_text())
    assert preview.film_seconds > target
    assert plan["duration_realization"]["settled_seconds"] == pytest.approx(preview.film_seconds)
    assert effects.may_grow + target == pytest.approx(LONGEST_FILM_SECONDS)


def test_a_trip_reports_the_flights_known_once_the_title_is_kept(tmp_path, capsys):
    from immich_memories.cli._pipeline_runner import _final_duration
    from immich_memories.processing.render_inputs import write_cut_titles
    from immich_memories.processing.timeline_budget import TimelinePlan
    from tests.test_memory_storyboard import _trip_plan

    config = Config()
    config.network.map_tiles = True
    plan = _trip_plan()
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    plain = read_storyboard(tmp_path).film_seconds
    write_cut_titles(
        tmp_path,
        title=None,
        subtitle=None,
        source=None,
        preset_params={
            "home_lat": 50.85,
            "home_lon": 4.35,
            "home_radius_km": 20.0,
            "location_name": "Testville",
            "trip_start": datetime(2024, 6, 8),
            "trip_end": datetime(2024, 6, 22),
        },
    )
    record = {"settled_seconds": plain}
    timeline = TimelinePlan(**plan["render_timing"]["timeline"])
    target = _final_duration(config, 60, timeline, record, memory_type="trip", attempt=tmp_path)
    assert target == timeline.target_duration
    assert record["settled_seconds"] > plain
    assert f"{record['settled_seconds']:.1f}s" in capsys.readouterr().out
