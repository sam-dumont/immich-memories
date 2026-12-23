"""Auto orientation follows the cut, including a no-render preview."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from immich_memories.analysis.runtime.smart_pipeline import PipelineResult
from immich_memories.cli import main
from immich_memories.cli._pipeline_runner import run_pipeline_and_generate
from immich_memories.config.loader import Config
from immich_memories.timeperiod import DateRange
from tests.conftest import make_clip


def test_cli_defaults_to_auto():
    with main.commands["generate"].make_context("generate", [], resilient_parsing=True) as ctx:
        assert ctx.params["orientation"] == "auto"


@pytest.mark.parametrize("no_render", [False, True])
@pytest.mark.parametrize(
    "orientation,width,height",
    [
        (None, 1080, 1920),
        ("auto", 1080, 1920),
        ("landscape", 1920, 1080),
        ("portrait", 1080, 1920),
        ("square", 1080, 1080),
    ],
)
def test_canvas_uses_selected_portrait_in_a_landscape_pool(
    tmp_path, no_render, orientation, width, height
):
    selected = [make_clip("kept-portrait", duration=5, width=1080, height=1920)]
    candidates = [
        *selected,
        *(make_clip(f"dropped-{i}", width=1920, height=1080) for i in range(3)),
    ]
    result = PipelineResult(
        selected_clips=selected, clip_segments={"kept-portrait": (0, 4)}, errors=[]
    )
    config = Config(
        cache={"database": str(tmp_path / "analysis.db"), "directory": str(tmp_path / "cache")}
    )
    destination = tmp_path / "memory.mp4"
    # WHY: the selector and renderer are the two external-work boundaries under inspection.
    with (
        patch("immich_memories.analysis.runtime.composition.build_smart_pipeline") as pipeline,
        patch("immich_memories.generate.generate_memory", return_value=destination) as generate,
        patch("immich_memories.cli._generation_preview.print_generation_preview") as preview,
    ):
        pipeline.return_value.run_editorial_source.return_value = (candidates, result)
        run_pipeline_and_generate(
            assets=[clip.asset for clip in candidates],
            client=MagicMock(),
            config=config,
            progress=MagicMock(),
            duration=60,
            transition="cut",
            music=None,
            no_music=True,
            output_path=destination,
            memory_type="year_in_review",
            person_names=[],
            date_range=DateRange(start=datetime(2026, 1, 1), end=datetime(2026, 12, 31)),
            upload_to_immich=False,
            album=None,
            output_orientation=orientation,
            output_resolution="1080p",
            no_render=no_render,
        )
    if no_render:
        generate.assert_not_called()
        canvas = preview.call_args.args[0].canvas
    else:
        params = generate.call_args.args[0]
        canvas = params.output_canvas
        assert [clip.asset.id for clip in params.clips] == ["kept-portrait"]
        assert params.clip_segments == {"kept-portrait": (0, 4)}
    assert (canvas.width, canvas.height) == (width, height)


def test_the_run_renders_on_the_canvas_selection_turned_the_cut_to(tmp_path):
    # Two short portrait shots and a long landscape one: selection turned the film landscape
    # and laid its shared slots there, so the run takes its answer rather than asking again.
    selected = [
        make_clip("tall-1", duration=3, width=1080, height=1920),
        make_clip("tall-2", duration=3, width=1080, height=1920),
        make_clip("wide", duration=20, width=1920, height=1080),
    ]
    result = PipelineResult(
        selected_clips=selected,
        clip_segments={"tall-1": (0, 3), "tall-2": (0, 3), "wide": (0, 20)},
        errors=[],
        stats={"film_orientation": "landscape"},
    )
    config = Config(
        cache={"database": str(tmp_path / "analysis.db"), "directory": str(tmp_path / "cache")}
    )
    # WHY: the selector and renderer are the two external-work boundaries under inspection.
    with (
        patch("immich_memories.analysis.runtime.composition.build_smart_pipeline") as pipeline,
        patch("immich_memories.generate.generate_memory", return_value=tmp_path / "f.mp4") as made,
    ):
        pipeline.return_value.run_editorial_source.return_value = (selected, result)
        run_pipeline_and_generate(
            assets=[clip.asset for clip in selected],
            client=MagicMock(),
            config=config,
            progress=MagicMock(),
            duration=60,
            transition="cut",
            music=None,
            no_music=True,
            output_path=tmp_path / "f.mp4",
            memory_type="year_in_review",
            person_names=[],
            date_range=DateRange(start=datetime(2026, 1, 1), end=datetime(2026, 12, 31)),
            upload_to_immich=False,
            album=None,
            output_orientation="auto",
            output_resolution="1080p",
        )

    assert made.call_args.args[0].output_canvas.orientation == "landscape"


@pytest.mark.parametrize(
    ("enabled", "flags", "uploads"),
    [
        (True, [], True),
        (True, ["--upload-to-immich"], True),
        (True, ["--no-upload-to-immich"], False),
        (False, [], False),
        (False, ["--upload-to-immich"], True),
        (False, ["--no-upload-to-immich"], False),
    ],
)
def test_generate_uploads_by_upload_enabled_unless_a_flag_decides(
    tmp_path, enabled, flags, uploads
):
    """The flag parsed by `generate` reaches the delivery decision the run returns (#2736)."""
    with main.commands["generate"].make_context("generate", flags, resilient_parsing=True) as ctx:
        flag = ctx.params["upload_to_immich"]
    selected = [make_clip("kept", duration=5, width=1920, height=1080)]
    result = PipelineResult(selected_clips=selected, clip_segments={"kept": (0, 4)}, errors=[])
    config = Config(
        cache={"database": str(tmp_path / "analysis.db"), "directory": str(tmp_path / "cache")},
        upload={"enabled": enabled},
    )
    destination = tmp_path / "memory.mp4"
    # WHY: the selector and renderer are the external-work boundaries; delivery is what's under test.
    with (
        patch("immich_memories.analysis.runtime.composition.build_smart_pipeline") as pipeline,
        patch("immich_memories.generate.generate_memory", return_value=destination),
    ):
        pipeline.return_value.run_editorial_source.return_value = (selected, result)
        _path, should_upload, _album = run_pipeline_and_generate(
            assets=[clip.asset for clip in selected],
            client=MagicMock(),
            config=config,
            progress=MagicMock(),
            duration=60,
            transition="cut",
            music=None,
            no_music=True,
            output_path=destination,
            memory_type="year_in_review",
            person_names=[],
            date_range=DateRange(start=datetime(2026, 1, 1), end=datetime(2026, 12, 31)),
            upload_to_immich=flag,
            album=None,
            output_resolution="1080p",
        )

    assert should_upload is uploads
