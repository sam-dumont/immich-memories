"""An opening title over the first clip is as bright without a rendering GPU as with one.

The clip's pre-render is already in the film's transfer. The GPU renderer draws on those
values; the CPU path tone-mapped the picture to SDR, darkened it there and converted it back,
so an HDR film opened far darker on a NAS than anywhere else (#3287).

Run: make test-integration-titles
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

os.environ["IMMICH_FORCE_CPU"] = "1"

from immich_memories.processing.encoding_plan import (  # noqa: E402
    EncodingPlan,
    HdrTransfer,
    OutputCodec,
)
from immich_memories.processing.hdr_utilities import (  # noqa: E402
    WHITE_10BIT,
    get_colorspace_filter,
    get_hdr_conversion_filter,
)
from immich_memories.titles.encoding import standalone_title_encoding_plan  # noqa: E402
from immich_memories.titles.generator import TitleScreenConfig  # noqa: E402
from immich_memories.titles.kernels import KERNELS_AVAILABLE, init_kernels  # noqa: E402
from immich_memories.titles.rendering_service import KernelRenderer, RenderingService  # noqa: E402
from immich_memories.titles.styles import TitleStyle  # noqa: E402
from tests.integration.conftest import requires_ffmpeg  # noqa: E402

pytestmark = [pytest.mark.integration, requires_ffmpeg, pytest.mark.xdist_group("ffmpeg")]

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures" / "hdr_samples"
FPS = 10
SIZE = (270, 480)
# 1.5 s in: the text has arrived, and the GPU's deblur has not started.
HOLD = 15


def _plan(transfer: str) -> EncodingPlan:
    return replace(
        standalone_title_encoding_plan(),
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "4", "-x265-params", "log-level=error"),
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )


def _first_clip(path: Path, source: str, transfer: str) -> Path:
    """Ten frames of a public sample in the film's transfer, as the assembler pre-renders it."""
    if source == "hdr":
        picture, own, primaries = SAMPLES / "dolby_vision_84.mov", "hlg", "bt2020"
        loop: list[str] = []
        read = "null"
    else:
        picture, own, primaries = SAMPLES / "ultrahdr_colorful_daisies.jpg", "sdr", "bt709"
        loop = ["-loop", "1"]
        read = "scale=1280:-2:out_color_matrix=bt709:out_range=tv"
    to_film = get_hdr_conversion_filter(own, transfer, source_primaries=primaries, required=True)
    width, height = SIZE
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error", *loop, "-i", str(picture), "-an",
            "-vf", f"{read},format=yuv420p10le{to_film},"
            f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"format=yuv420p10le{get_colorspace_filter(transfer)}:range=tv",
            "-r", str(FPS), "-frames:v", "10",
            "-c:v", "libx265", "-crf", "4", "-x265-params", "log-level=error", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def _planes(path: Path, frame: int) -> np.ndarray:
    """One frame's Y, Cb and Cr on the 10-bit scale."""
    raw = subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
            "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "pipe:1",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, "<u2").reshape(3, SIZE[1], SIZE[0]).astype(np.float32)


def _opening(out: Path, transfer: str, clip: Path, *, kernels: bool) -> Path:
    service = RenderingService(
        TitleScreenConfig(use_gpu_rendering=False, encoding_plan=_plan(transfer))
    )
    if kernels:
        # The kernels run on the CPU here: the same code as on a GPU, on any machine.
        from immich_memories.titles.kernel_video import create_title_video_gpu
        from immich_memories.titles.renderer_kernels import KernelTitleConfig

        assert init_kernels() is not None

        def without_effects(**settings) -> KernelTitleConfig:
            # The moving lights and the grain are GPU effects the CPU path does without.
            return KernelTitleConfig(**{**settings, "enable_bokeh": False, "enable_noise": False})

        service._use_gpu = True
        service._kernels = KernelRenderer(create_title_video_gpu, without_effects, init_kernels)
    return service.create_title_video(
        "Summer",
        None,
        TitleStyle(name="levels", animation_preset="slow_fade"),
        out,
        width=SIZE[0],
        height=SIZE[1],
        duration=3.5,
        fps=FPS,
        animated_background=False,
        content_clip_path=clip,
        content_continues=True,
        fade_from_white=True,
    )


@pytest.mark.skipif(not KERNELS_AVAILABLE, reason="no kernel library wheel for this platform")
@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize("source", ["hdr", "sdr"])
def test_both_renderers_open_an_hdr_film_at_the_same_levels(
    tmp_path: Path, source: str, transfer: str
) -> None:
    clip = _first_clip(tmp_path / "first.mp4", source, transfer)
    cpu = _opening(tmp_path / "cpu.mp4", transfer, clip, kernels=False)
    gpu = _opening(tmp_path / "gpu.mp4", transfer, clip, kernels=True)

    # Averaged over 10 x 10 tiles, so the text's edges don't have to line up.
    tiles = (3, SIZE[1] // 10, 10, SIZE[0] // 10, 10)
    ours, theirs = _planes(cpu, HOLD), _planes(gpu, HOLD)
    for name, mine, other in zip(
        ("luma", "blue", "red"),
        ours.reshape(tiles).mean(axis=(2, 4)),
        theirs.reshape(tiles).mean(axis=(2, 4)),
        strict=True,
    ):
        assert abs(mine.mean() - other.mean()) < 4, name
        for share in (5, 50, 95):
            apart = abs(np.percentile(mine, share) - np.percentile(other, share))
            assert apart < 8, f"{name} differs by {apart:.0f} codes at its {share}th percentile"
    text = abs(ours[0].max() - theirs[0].max())
    assert text < 12, f"the text's white differs by {text:.0f} codes"
    # Both come out of the white the film's dips and cards use.
    for film in (cpu, gpu):
        assert abs(_planes(film, 0)[0].mean() - WHITE_10BIT[transfer]) < 4
