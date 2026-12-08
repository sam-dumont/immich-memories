"""`runs album` and `generate --create-album`: the CLI ends in the same album step (#3011)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from immich_memories.api.immich import ImmichAPIError
from immich_memories.cli import _pipeline_runner
from immich_memories.cli.runs_album import AlbumRequest
from immich_memories.db import open_store
from immich_memories.operations.album_stills import STILLS_FILE
from immich_memories.operations.run_index import RUN_FILE
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.timeperiod import DateRange
from immich_memories.tracking import RunDatabase
from tests.conftest import make_asset
from tests.immich_fakes import fake_immich_client
from tests.web_api_fixtures import PLAN, config_in, save_run

RUN = "20261207_090000_abcd"


def _immich(albums=()):
    # WHY: Immich is the external boundary; creating and filling the album are its writes.
    client = fake_immich_client()
    client.get_albums.return_value = list(albums)
    client.create_album.return_value = "album-new"
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": True} for asset_id in ids
    ]
    return client


def _invoke(config, client, *args: str):
    from immich_memories.cli import main

    @contextmanager
    def opened(_config):
        yield client

    # WHY: the CLI group loads the user's real config; Immich is the external boundary.
    with (
        patch("immich_memories.cli.init_config_dir"),
        patch("immich_memories.cli.get_config", return_value=config),
        patch("immich_memories.config.get_config", return_value=config),
        patch("immich_memories.cli.runs_upload.immich_client", opened),
    ):
        return CliRunner().invoke(main, list(args), catch_exceptions=False)


def test_runs_album_makes_the_album_and_a_second_run_adds_nothing(tmp_path):
    config = config_in(tmp_path)
    config.immich.public_url = "https://photos.example"
    save_run(config, RUN)
    client = _immich()

    first = _invoke(config, client, "runs", "album", RUN)
    client.get_albums.return_value = [{"id": "album-new"}]
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": False, "error": "duplicate"} for asset_id in ids
    ]
    again = _invoke(config, client, "runs", "album", RUN[:12])

    assert first.exit_code == 0, first.output
    assert "Made the album" in first.output
    assert "2 new items" in first.output
    assert "https://photos.example/albums/album-new" in first.output
    assert again.exit_code == 0, again.output
    assert "Added to the album" in again.output
    assert "0 new items, 2 already there" in again.output
    client.create_album.assert_called_once()


def test_runs_album_photos_only_puts_the_videos_still_in_place_of_the_video(tmp_path):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN)
    # A still made by an earlier photos-only album: tests/test_album_stills.py makes one.
    (attempt / STILLS_FILE).write_text(
        json.dumps({RUN: {"lake-1": {"still": "still-kept", "stacked": True}}})
    )
    client = _immich()
    client.get_asset.return_value = make_asset("still-kept")

    result = _invoke(config, client, "runs", "album", RUN, "--photos-only")

    assert result.exit_code == 0, result.output
    client.add_assets_to_album.assert_called_once_with("album-new", ["garden-1", "still-kept"])
    assert "1 video as a still, stacked under the video, kept from before" in result.output
    client.upload_asset.assert_not_called()


def test_runs_album_failure_exits_one_naming_the_album_step(tmp_path):
    import httpx

    config = config_in(tmp_path)
    config.immich.url = "http://immich.internal.example:2283"
    save_run(config, RUN)
    client = _immich()
    client.get_albums.side_effect = httpx.ConnectError("no route to immich.internal.example")

    result = _invoke(config, client, "runs", "album", RUN)

    assert result.exit_code == 1
    assert "album step" in result.output
    assert "immich.internal.example" not in result.output


def test_runs_album_says_so_for_an_unknown_run(tmp_path):
    config = config_in(tmp_path)

    result = _invoke(config, _immich(), "runs", "album", "nope")

    assert result.exit_code == 1
    assert "Run not found" in result.output


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["--photos-only"], "--create-album"),
        (["--create-album", "--dry-run"], "--no-render"),
    ],
)
def test_generate_refuses_an_album_it_cannot_make(tmp_path, args, said):
    config = config_in(tmp_path)

    result = _invoke(config, _immich(), "generate", "--year", "2024", *args)

    assert result.exit_code == 2
    assert said in result.output


# ── generate --create-album --no-render: the cut it keeps becomes the album ──


def _finish_without_rendering(config, client, attempt: Path, cut_album) -> None:
    result = SimpleNamespace(
        selected_clips=[],
        clip_segments={},
        stats={"editorial_attempt_directory": str(attempt)},
    )
    _pipeline_runner._finish_without_rendering(
        pipeline_result=result,
        timeline_plan=TimelinePlan(
            target_duration=60.0,
            content_budget=50.0,
            title_budget=9.5,
            title_duration=3.5,
            ending_duration=4.0,
            divider_duration=2.0,
            max_dividers=0,
            transition_budget=4.0,
        ),
        assets=[],
        photo_assets=[],
        config=config,
        output_canvas=OutputCanvas(width=1920, height=1080, orientation="landscape"),
        output_path=tmp_output(config),
        memory_type="monthly_highlights",
        date_range=DateRange(datetime(2024, 6, 1), datetime(2024, 6, 30, 23, 59, 59)),
        should_upload=False,
        album_name=None,
        music=None,
        no_music=True,
        progress=MagicMock(),
        task=None,
        title=None,
        subtitle=None,
        # What run_pipeline_and_generate hands it.
        cut_run={
            "memory_key": None,
            "people": (),
            "person_name": None,
            "person_names": (),
            "source": "manual",
        },
        client=client,
        cut_album=cut_album,
    )


def tmp_output(config) -> Path:
    return config.output.output_path / "june.mp4"


def _attempt(tmp_path: Path, plan: dict = PLAN) -> Path:
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    (attempt / "plan.private.json").write_text(json.dumps(plan))
    return attempt


@pytest.mark.parametrize("photos_only", [False, True])
def test_no_render_with_create_album_makes_the_album_of_the_kept_cut(tmp_path, photos_only):
    config = config_in(tmp_path)
    client = _immich()
    # Photos alone: what a photos-only album does with a video is tests/test_album_stills.py's.
    photos = {**PLAN, "carriers": [PLAN["carriers"][1]]}

    _finish_without_rendering(
        config, client, _attempt(tmp_path, photos), AlbumRequest(photos_only=photos_only)
    )

    expected = ["garden-1"]
    client.add_assets_to_album.assert_called_once_with("album-new", expected)
    (run,) = RunDatabase(open_store(config)).list_runs(limit=5, status=None)
    assert (run.immich_album_id, run.output_path) == ("album-new", None)


def test_no_render_without_the_flag_writes_nothing_to_immich(tmp_path):
    config = config_in(tmp_path)
    client = _immich()

    _finish_without_rendering(config, client, _attempt(tmp_path), None)

    client.create_album.assert_not_called()
    client.add_assets_to_album.assert_not_called()


# ── generate --create-album with a film: the uploaded film joins its pictures ─


def test_after_a_render_the_uploaded_film_goes_into_the_album(tmp_path):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN, output_path="/films/june.mp4", immich_asset_id="film-asset")
    (attempt / RUN_FILE).write_text(json.dumps({"run_id": RUN}))
    client = _immich()

    _pipeline_runner._album_after_film(config, client, attempt, AlbumRequest())

    client.add_assets_to_album.assert_called_once_with(
        "album-new", ["garden-1", "lake-1", "film-asset"]
    )


def test_after_a_render_a_failed_album_step_exits_one_and_says_how_to_retry(tmp_path, capsys):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN, output_path="/films/june.mp4")
    (attempt / RUN_FILE).write_text(json.dumps({"run_id": RUN}))
    client = _immich()
    client.create_album.side_effect = ImmichAPIError("Forbidden", status_code=403)

    with pytest.raises(SystemExit) as exited:
        _pipeline_runner._album_after_film(config, client, attempt, AlbumRequest())

    out = capsys.readouterr().out
    assert exited.value.code == 1
    assert "album step" in out
    assert f"runs album {RUN}" in out


def test_after_a_render_without_the_flag_nothing_is_written_to_immich(tmp_path):
    client = _immich()

    _pipeline_runner._album_after_film(config_in(tmp_path), client, tmp_path, None)

    client.get_albums.assert_not_called()
