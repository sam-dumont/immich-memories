"""A stop that reaches the app and its FFmpeg together ends the run; it is no music failure."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from immich_memories import generate as generate_module
from immich_memories.cli.termination import stop_on_signals
from immich_memories.generate_music import MusicSelection
from immich_memories.generate_music_first import FilmMusic
from immich_memories.generate_settings import run_music_phase
from immich_memories.tracking.run_database import RunDatabase
from tests.test_cli_llm_cost_visible import _WINDOW, _config, _finished_selection, _source_pipeline
from tests.test_cli_runs_render import RUN, _invoke
from tests.test_cli_runs_render import _config as _runs_config
from tests.test_delivery_retry import _prepare_generation
from tests.web_api_fixtures import save_run

STOPS = [signal.SIGINT, signal.SIGTERM]


@pytest.fixture(params=["default", "ignored"])
def started_with(request: pytest.FixtureRequest) -> Iterator[None]:
    """How the process was started: a script's background job ignores SIGINT, PID 1 SIGTERM."""
    before = {stop: signal.getsignal(stop) for stop in STOPS}
    if request.param == "ignored":
        for stop in STOPS:
            signal.signal(stop, signal.SIG_IGN)
    else:
        # A SIGTERM nothing handles ends the test run itself, so only SIGINT keeps its default.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    yield
    for stop, handler in before.items():
        signal.signal(stop, handler)


def _ffmpeg_ends(stop: signal.Signals | None) -> None:
    """FFmpeg exits 255 on the signal the whole process group received."""
    if stop is not None:
        os.kill(os.getpid(), stop)
    raise subprocess.CalledProcessError(255, "ffmpeg")


def _film_with_music(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    params, events = _prepare_generation(
        tmp_path, monkeypatch, upload_enabled=True, client=object(), no_music=False
    )
    monkeypatch.setattr(generate_module, "run_music_phase", run_music_phase)
    track = FilmMusic(MusicSelection(tmp_path / "track.wav"))
    monkeypatch.setattr(generate_module, "make_film_music", lambda *_args: track)
    return params, events


@pytest.mark.parametrize("stop", STOPS)
def test_a_stop_while_the_music_is_mixed_ends_the_run_and_uploads_nothing(
    tmp_path, monkeypatch, started_with, stop
):
    params, events = _film_with_music(tmp_path, monkeypatch)
    # WHY: FFmpeg mixing the track is the process boundary the signal ends.
    monkeypatch.setattr(
        "immich_memories.generate_music.apply_music_file", lambda *_a, **_k: _ffmpeg_ends(stop)
    )

    with pytest.raises(KeyboardInterrupt), stop_on_signals():
        generate_module.generate_memory(params)

    assert RunDatabase().get_run("delivery-run").status == "cancelled"
    assert events == []


@pytest.mark.parametrize("stop", STOPS)
def test_a_stop_while_the_music_is_generated_ends_the_run(
    tmp_path, monkeypatch, started_with, stop
):
    params, events = _film_with_music(tmp_path, monkeypatch)

    async def generate() -> None:
        _ffmpeg_ends(stop)

    # WHY: the generator is the model boundary; it runs under asyncio.run, as the real one does.
    monkeypatch.setattr(generate_module, "make_film_music", lambda *_args: asyncio.run(generate()))

    with pytest.raises(KeyboardInterrupt), stop_on_signals():
        generate_module.generate_memory(params)

    assert RunDatabase().get_run("delivery-run").status == "cancelled"
    assert events == []


def test_music_that_fails_by_itself_still_leaves_the_film_and_its_upload(tmp_path, monkeypatch):
    params, events = _film_with_music(tmp_path, monkeypatch)
    # WHY: the same FFmpeg boundary, failing with the same exit code and no signal sent.
    monkeypatch.setattr(
        "immich_memories.generate_music.apply_music_file", lambda *_a, **_k: _ffmpeg_ends(None)
    )

    with stop_on_signals():
        generate_module.generate_memory(params)

    run = RunDatabase().get_run("delivery-run")
    assert run.status == "completed"
    assert any("optional_music_failed" in warning for warning in run.warnings)
    assert events == ["final-probe", "upload"]


@pytest.mark.parametrize("stop", STOPS)
def test_generate_stops_its_render_on_either_signal(tmp_path, started_with, stop):
    from immich_memories.cli._pipeline_runner import run_pipeline_and_generate

    result = _finished_selection()
    pipeline = _source_pipeline(result)
    pipeline.run_editorial_source.side_effect = lambda *_a, **_k: (result.selected_clips, result)
    output = tmp_path / "memory.mp4"

    def render(_params):
        os.kill(os.getpid(), stop)
        return output

    # WHY: the selection reads a library and models; the signal comes after it.
    with (
        patch(
            "immich_memories.analysis.runtime.composition.build_smart_pipeline",
            return_value=pipeline,
        ),
        # WHY: the FFmpeg render, standing in as the step the signal arrives in.
        patch("immich_memories.generate.generate_memory", side_effect=render),
        pytest.raises(KeyboardInterrupt),
    ):
        run_pipeline_and_generate(
            assets=[result.selected_clips[0].asset, result.selected_clips[2].asset],
            photo_assets=[result.selected_clips[1].asset],
            include_photos=True,
            client=MagicMock(),
            config=_config(tmp_path),
            progress=MagicMock(),
            duration=60,
            transition="cut",
            music=None,
            no_music=True,
            output_path=output,
            memory_type="monthly_highlights",
            person_names=[],
            date_range=_WINDOW,
            upload_to_immich=False,
            album=None,
        )


@pytest.mark.parametrize("stop", STOPS)
def test_runs_render_stops_on_either_signal(tmp_path, started_with, stop):
    config = _runs_config(tmp_path)
    save_run(config, RUN)

    class Rendered(list):
        def append(self, _call) -> None:
            os.kill(os.getpid(), stop)

    result = _invoke(config, ["runs", "render", RUN], Rendered())

    assert result.exit_code == 1
    assert "/films/june.mp4" not in result.output
