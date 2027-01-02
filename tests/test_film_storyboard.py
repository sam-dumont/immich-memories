"""A film's storyboard is the cut it played: the revision's removals, swaps, trims and additions."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from immich_memories.analysis.sources.snapshot import SNAPSHOT_NAME, source_payload
from immich_memories.api.models import AssetType
from immich_memories.operations.film_storyboard import ADDED_REASON, film_storyboard
from immich_memories.operations.storyboard import PLAN_FILE, PROJECTION_FILE
from tests.conftest import make_asset

_PLAN = {
    "story": {"thesis": "June.", "episodes": [{"episode": "june", "title": "June"}]},
    "content_cap_seconds": 10.0,
    "carriers": [
        {
            "asset_id": "garden-1",
            "taken": "2024-06-08T12:00:00",
            "story_episode": "june",
            "kind": "photo",
            "seconds": 3.0,
            "why": "June: lunch",
            "moment_alternatives": ["garden-2"],
        },
        {
            "asset_id": "lake-1",
            "taken": "2024-06-21T18:00:00",
            "story_episode": "june",
            "kind": "video",
            "seconds": 4.0,
            "why": "June: the lake",
        },
        {
            "asset_id": "tent-1",
            "taken": "2024-06-22T08:00:00",
            "story_episode": "june",
            "kind": "photo",
            "seconds": 3.0,
            "why": "June: the tent",
        },
    ],
}


def _photo(asset_id: str, taken: str):
    photo = make_asset(asset_id, file_created_at=datetime.fromisoformat(taken), duration=None)
    return photo.model_copy(update={"type": AssetType.IMAGE})


@pytest.fixture
def attempt(tmp_path: Path) -> Path:
    (tmp_path / PLAN_FILE).write_text(json.dumps(_PLAN))
    intervals = {"garden-1": [0.0, 3.0], "lake-1": [10.0, 14.0], "tent-1": [0.0, 3.0]}
    (tmp_path / PROJECTION_FILE).write_text(json.dumps({"intervals": intervals}))
    pool = [
        _photo("garden-2", "2024-06-08T12:01:00"),
        _photo("birthday", "2024-06-15T15:00:00"),
    ]
    (tmp_path / SNAPSHOT_NAME).write_text(json.dumps(source_payload(pool)))
    return tmp_path


def test_a_film_of_the_cut_as_chosen_reads_the_cut(attempt):
    board = film_storyboard(attempt, None)

    assert board is not None
    assert [shot.asset_id for shot in board.shots] == ["garden-1", "lake-1", "tent-1"]


def test_a_film_from_a_revision_plays_what_the_owner_kept_unsqueezed(attempt):
    edits = {
        "removed_asset_ids": ["tent-1"],
        "replacements": [{"original": "garden-1", "replacement": "garden-2"}],
        "interval_edits": [{"asset_id": "lake-1", "selected_interval": [10.0, 12.0]}],
        "added_asset_ids": ["birthday"],
    }

    board = film_storyboard(attempt, edits)

    assert board is not None
    assert [shot.asset_id for shot in board.shots] == ["garden-2", "birthday", "lake-1"]
    shots = {shot.asset_id: shot for shot in board.shots}
    assert shots["lake-1"].seconds == 2.0
    assert shots["birthday"].reason == ADDED_REASON
    assert shots["birthday"].seconds == 3.0
    # The owner's edits are the last pass: nothing they kept is squeezed into the old budget.
    assert board.total_seconds == 8.0


def test_an_attempt_without_a_plan_has_no_storyboard(tmp_path):
    assert film_storyboard(tmp_path, {"removed_asset_ids": ["x"]}) is None


def test_runs_story_of_a_film_prints_the_revision_it_was_rendered_from(tmp_path):
    from unittest.mock import patch

    from click.testing import CliRunner

    from immich_memories.cli import main
    from immich_memories.db import open_store
    from immich_memories.store.owner_edits import keep_owner_edits
    from tests.web_api_fixtures import config_in, save_run

    config = config_in(tmp_path)
    film = tmp_path / "videos" / "june-film.mp4"
    attempt = save_run(config, "20260913_080000_film", output_path=str(film))
    save_run(config, "20260913_070000_kept", output_path=str(tmp_path / "videos" / "as-cut.mp4"))
    keep_owner_edits(
        open_store(config),
        {"edit_id": "e1", "removed_asset_ids": ["garden-1"]},
        film=film,
        attempt=attempt,
    )

    def story(run_id: str) -> str:
        # WHY: the CLI group loads the user's real config directory on startup.
        with (
            patch("immich_memories.cli.init_config_dir"),
            patch("immich_memories.cli.get_config", return_value=config),
            patch("immich_memories.config.get_config", return_value=config),
        ):
            result = CliRunner().invoke(main, ["runs", "story", run_id], catch_exceptions=False)
        return result.output

    assert "1 picture," in story("20260913_080000_film")
    assert "2 pictures" in story("20260913_070000_kept")


def test_a_finished_film_is_read_at_the_times_it_was_rendered_with(tmp_path):
    """`runs story`, `runs why`, the review page and the pool name the film's own times."""
    from unittest.mock import patch

    from click.testing import CliRunner

    from immich_memories.cli import main
    from immich_memories.db import open_store
    from immich_memories.tracking import RunDatabase
    from tests.web_api_fixtures import api_client, config_in, save_run, selection_trace

    run_id = "20260913_080000_ab12"
    config = config_in(tmp_path)
    save_run(
        config,
        run_id,
        trace=selection_trace(),
        output_path=str(tmp_path / "videos" / "june.mp4"),
        output_duration_seconds=66.9,
    )
    db = RunDatabase(open_store(config))
    db.record_shot_times(run_id, {"garden-1": (3.5, 4.2), "lake-1": (61.0, 3.4)})

    def runs(*args: str) -> str:
        # WHY: the CLI group loads the user's real config directory on startup.
        with (
            patch("immich_memories.cli.init_config_dir"),
            patch("immich_memories.cli.get_config", return_value=config),
            patch("immich_memories.config.get_config", return_value=config),
        ):
            return CliRunner().invoke(main, ["runs", *args], catch_exceptions=False).output

    story = runs("story", run_id)
    assert "1:06 of film" in story and "about" not in story.splitlines()[1]
    assert "0:03" in story and "1:01" in story
    assert "in the cut at 1:01" in runs("why", "lake-1", "--run", run_id)

    cut = api_client(config).get(f"/api/v1/runs/{run_id}/cut").json()
    assert cut["film_seconds"] == 66.9
    assert [(shot["start"], shot["seconds"]) for shot in cut["shots"]] == [(3.5, 4.2), (61.0, 3.4)]


def test_the_review_page_of_a_revisions_film_keeps_the_cut_it_edits(tmp_path):
    """A film of an edited cut plays other shots: the cut under review isn't re-timed by it."""
    from immich_memories.db import open_store
    from immich_memories.operations.film_storyboard import cut_storyboard, run_storyboard
    from immich_memories.operations.storyboard import read_storyboard
    from immich_memories.store.owner_edits import keep_owner_edits
    from immich_memories.tracking import RunDatabase
    from tests.web_api_fixtures import config_in, save_run

    config = config_in(tmp_path)
    store = open_store(config)
    film = tmp_path / "videos" / "june.mp4"
    attempt = save_run(config, "r1", output_path=str(film), output_duration_seconds=20.0)
    keep_owner_edits(
        store, {"edit_id": "e1", "removed_asset_ids": ["garden-1"]}, film=film, attempt=attempt
    )
    RunDatabase(store).record_shot_times("r1", {"lake-1": (3.5, 4.0)})
    run = RunDatabase(store).get_run("r1")

    assert cut_storyboard(store, run, attempt) == read_storyboard(attempt)
    board = run_storyboard(store, run, attempt)
    assert board is not None
    assert [(shot.asset_id, shot.start) for shot in board.shots] == [("lake-1", 3.5)]


def test_a_trips_estimate_is_given_the_maps_and_home_the_render_is_given(tmp_path: Path) -> None:
    """The plan never recorded `network.map_tiles` or the home base; the estimate asks for them."""
    from immich_memories.config.loader import Config
    from immich_memories.operations.film_storyboard import title_extras_of
    from immich_memories.processing.render_inputs import write_cut_titles

    config = Config()
    config.network.map_tiles = True
    config.title_screens.map_move_min_seconds = 5.0
    config.title_screens.map_move_max_seconds = 9.0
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

    extras = title_extras_of(config, tmp_path)

    assert extras["map_tiles"] is True
    assert (extras["map_move"].min_seconds, extras["map_move"].max_seconds) == (5.0, 9.0)
    assert (extras["home_lat"], extras["home_lon"], extras["home_radius_km"]) == (50.85, 4.35, 20.0)
    assert extras["trip_title_text"]


def test_film_and_review_keep_a_person_at_each_end_in_the_saved_screen_order(attempt):
    from immich_memories.operations.film_storyboard import film_carriers

    plan = json.loads((attempt / PLAN_FILE).read_text())
    first, middle, last = plan["carriers"]
    plan["carriers"] = [middle, first, last]
    order = [shot["asset_id"] for shot in plan["carriers"]]
    plan["render_timing"] = {"source_ids": order}
    (attempt / PLAN_FILE).write_text(json.dumps(plan))

    assert [row["asset_id"] for row in film_carriers(attempt, None)] == order
    assert [shot.asset_id for shot in film_storyboard(attempt, None).shots] == order
