"""Behavioral tests for resolving one output canvas per generation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from immich_memories.cli._pipeline_runner import _configure_output_canvas
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_photos import detect_photo_resolution
from immich_memories.generate_settings import build_assembly_settings
from immich_memories.processing.output_canvas import OutputCanvas, resolve_output_canvas
from tests.conftest import make_clip


def _clip(width: int, height: int) -> SimpleNamespace:
    return SimpleNamespace(width=width, height=height)


def test_explicit_landscape_canvas_overrides_config_and_portrait_majority() -> None:
    """A command-level canvas must win over both config and source orientation."""
    clips = [_clip(1080, 1920), _clip(1080, 1920)]

    canvas = resolve_output_canvas(
        resolution="1080p",
        orientation="landscape",
        configured_resolution=(3840, 2160),
        clips=clips,
    )

    assert canvas == OutputCanvas(width=1920, height=1080, orientation="landscape")


def test_auto_resolution_uses_source_tier_and_explicit_orientation() -> None:
    """Auto chooses the source tier but does not override an explicit orientation."""
    clips = [_clip(3840, 2160), _clip(2160, 3840), _clip(1920, 1080)]

    canvas = resolve_output_canvas(
        resolution="auto",
        orientation="portrait",
        configured_resolution=(1920, 1080),
        clips=clips,
    )

    assert canvas == OutputCanvas(width=2160, height=3840, orientation="portrait")


def test_implicit_canvas_uses_configured_tier_and_source_orientation() -> None:
    """Without a command orientation, portrait source majority rotates the config tier once."""
    clips = [_clip(1080, 1920), _clip(1080, 1920), _clip(1920, 1080)]

    canvas = resolve_output_canvas(
        resolution=None,
        orientation=None,
        configured_resolution=(1280, 720),
        clips=clips,
    )

    assert canvas == OutputCanvas(width=720, height=1280, orientation="portrait")


def test_square_canvas_uses_short_edge_of_resolution_tier() -> None:
    """Square output is a real canvas, not a landscape canvas with a later crop."""
    canvas = resolve_output_canvas(
        resolution="1080p",
        orientation="square",
        configured_resolution=(3840, 2160),
        clips=[],
    )

    assert canvas == OutputCanvas(width=1080, height=1080, orientation="square")


def test_photo_and_assembly_consume_the_same_explicit_canvas() -> None:
    """Photo intermediates cannot silently use config/source geometry."""
    params = GenerationParams(
        clips=[
            make_clip("portrait-1", width=1080, height=1920),
            make_clip("portrait-2", width=1080, height=1920),
        ],
        output_path=Path("/tmp/out.mp4"),
        config=Config(output={"resolution": "4k"}),
        output_resolution="1080p",
        output_orientation="landscape",
    )

    settings = build_assembly_settings(params, [])

    assert detect_photo_resolution(params) == (1920, 1080)
    assert settings.target_resolution == (1920, 1080)
    assert params.output_canvas == OutputCanvas(1920, 1080, "landscape")


@pytest.mark.parametrize(
    ("tier", "resolution", "orientation", "expected"),
    [
        ("basic", "4k", "portrait", (1080, 1920)),
        ("basic", "auto", "landscape", (1920, 1080)),
        ("basic", "4k", "square", (1080, 1080)),
        ("basic", "720p", "portrait", (720, 1280)),
        ("gpu", "4k", "portrait", (2160, 3840)),
        ("full", "4k", "portrait", (2160, 3840)),
    ],
)
def test_generation_tier_bounds_both_photo_and_assembly_canvas(
    tier, resolution, orientation, expected
):
    params = GenerationParams(
        clips=[make_clip("portrait", width=2160, height=3840)],
        output_path=Path("/tmp/nas-out.mp4"),
        config=Config(
            tier=tier,
            output={"resolution": "4k"},
            llm={"enabled": True, "base_url": "http://localhost:11434/v1", "model": "test-model"},
        ),
        output_resolution=resolution,
        output_orientation=orientation,
    )
    assert detect_photo_resolution(params) == expected
    assert build_assembly_settings(params, []).target_resolution == expected


@pytest.mark.parametrize(
    ("tier", "size"), [("basic", (1080, 1920)), ("gpu", (2160, 3840)), ("full", (2160, 3840))]
)
def test_a_film_is_planned_at_the_size_its_tier_renders(tier, size):
    """Basic stops at 1080p. Planned in 4K, its film would go without the effects that are too
    much there, and then be drawn in full HD."""
    config = Config()
    config.tier = tier

    canvas = _configure_output_canvas(
        clips=[],
        photo_assets=None,
        config=config,
        output_resolution="4k",
        output_orientation="portrait",
    )

    assert (canvas.width, canvas.height) == size
