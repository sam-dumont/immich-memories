"""A film's ending, drawn from its last clip on both title renderers and in every transfer.

The GPU kernels and the FFmpeg graph are two drawings of one move, so they are held to the
same frames: the first is the clip's next one, the picture changes on every frame until the
end, it only gets closer to the fade colour, and the last is the film's reference white.

Run: make test-integration-titles
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

os.environ["IMMICH_FORCE_CPU"] = "1"

from immich_memories.ending_timing import ENDING_SECONDS, source_seconds  # noqa: E402
from immich_memories.processing.assembly_config import (  # noqa: E402
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import (  # noqa: E402
    EncodingPlan,
    HdrTransfer,
    OutputCodec,
)
from immich_memories.processing.hdr_utilities import (
    WHITE_10BIT,  # noqa: E402
    get_colorspace_filter,  # noqa: E402
)
from immich_memories.processing.video_assembler import VideoAssembler  # noqa: E402
from immich_memories.titles.encoding import standalone_title_encoding_plan  # noqa: E402
from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator  # noqa: E402
from immich_memories.titles.kernels import KERNELS_AVAILABLE, init_kernels  # noqa: E402
from immich_memories.titles.rendering_service import KernelRenderer  # noqa: E402
from tests.integration.conftest import requires_ffmpeg  # noqa: E402

pytestmark = [pytest.mark.integration, requires_ffmpeg]

FPS = 30
FRAMES = int(ENDING_SECONDS * FPS)
LANDSCAPE, PORTRAIT = (320, 180), (180, 320)


def _plan(transfer: str) -> EncodingPlan:
    if transfer == "sdr":
        return standalone_title_encoding_plan()
    return replace(
        standalone_title_encoding_plan(),
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "8", "-x265-params", "log-level=error"),
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )


def _borrowed_end(path: Path, size: tuple[int, int], transfer: str) -> Path:
    """A second of dark grey ramps sliding sideways, as the last clip's pre-render."""
    width, height = size
    layout, top = ("yuv420p", 255) if transfer == "sdr" else ("yuv420p10le", 1023)
    neutral = (top + 1) // 2
    codec = (
        ["-c:v", "libx264", "-qp", "0"]
        if transfer == "sdr"
        else ["-c:v", "libx265", "-crf", "4", "-x265-params", "log-level=error"]
    )
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", f"color=c=gray:s={width}x{height}:r={FPS}:d=1,format={layout},"
            f"geq=lum='{top}*(0.1+0.4*mod(X+T*120,160)/160)':cb={neutral}:cr={neutral}"
            f"{get_colorspace_filter(transfer)}:range=tv",
            *codec, str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def _luma(path: Path, size: tuple[int, int]) -> np.ndarray:
    """Every frame's luma on the 10-bit scale."""
    raw = subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
            "-vf", "format=yuv420p10le,extractplanes=y",
            "-f", "rawvideo", "-pix_fmt", "gray10le", "pipe:1",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, "<u2").reshape(-1, size[1], size[0]).astype(np.float32)


def _ending(tmp_path: Path, clip: Path, size: tuple[int, int], transfer: str, gpu: bool) -> Path:
    config = TitleScreenConfig(
        resolution_width=size[0],
        resolution_height=size[1],
        fps=FPS,
        encoding_plan=_plan(transfer),
        use_gpu_rendering=False,
    )
    out = tmp_path / ("gpu" if gpu else "software")
    out.mkdir()
    generator = TitleScreenGenerator(config=config, output_dir=out)
    if gpu:
        # The kernels run on the CPU here: the same code as on a GPU, on any machine.
        from immich_memories.titles.kernel_video import create_title_video_gpu
        from immich_memories.titles.renderer_kernels import KernelTitleConfig

        assert init_kernels() is not None
        generator._rendering._use_gpu = True
        generator._rendering._kernels = KernelRenderer(
            create_title_video_gpu, KernelTitleConfig, init_kernels
        )
    return generator.generate_ending_screen(content_clip_path=clip).path


@pytest.mark.parametrize("size", [LANDSCAPE, PORTRAIT])
@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_both_renderers_draw_the_same_ending(tmp_path: Path, size, transfer: str) -> None:
    clip = _borrowed_end(tmp_path / "last.mp4", size, transfer)
    source = _luma(clip, size)
    renderers = [False, True] if KERNELS_AVAILABLE else [False]
    drawn = [_luma(_ending(tmp_path, clip, size, transfer, gpu), size) for gpu in renderers]

    for frames in drawn:
        assert len(frames) == FRAMES
        assert np.abs(frames[0] - source[0]).mean() < 8, "the ending does not start on the clip"
        light = frames.mean(axis=(1, 2))
        assert abs(light[-1] - WHITE_10BIT[transfer]) < 6
        # Once the colour is coming, every frame is lighter: no stretch holds still.
        coming = light[int(0.3 * FRAMES) : -3]
        assert all(after > before for before, after in pairwise(coming))
    if len(drawn) == 2:
        apart = np.abs(drawn[0].mean(axis=(1, 2)) - drawn[1].mean(axis=(1, 2)))
        assert apart.max() < 12, f"the renderers differ by {apart.max():.0f} at {apart.argmax()}"


@pytest.mark.parametrize("gpu", [False, True])
def test_a_moving_picture_keeps_moving_while_it_softens(tmp_path: Path, gpu: bool) -> None:
    if gpu and not KERNELS_AVAILABLE:
        pytest.skip("no kernel library wheel for this platform")
    clip = _borrowed_end(tmp_path / "last.mp4", LANDSCAPE, "sdr")
    source = _luma(clip, LANDSCAPE)
    frames = _luma(_ending(tmp_path, clip, LANDSCAPE, "sdr", gpu), LANDSCAPE)

    def shape(frame: np.ndarray) -> np.ndarray:
        return (frame - frame.mean()) / (frame.std() + 1e-6)

    # Half blurred, a frame is still recognisably the clip's own picture of that moment.
    for index in (3, 9, 15, 21):
        expected = source_seconds(index / FPS, 1.0, ENDING_SECONDS) * FPS
        match = [float((shape(frames[index]) * shape(frame)).mean()) for frame in source]
        assert abs(int(np.argmax(match)) - expected) <= 1.5


def test_the_last_clips_sound_runs_on_under_the_ending(tmp_path: Path) -> None:
    clip = tmp_path / "talking.mp4"
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:d=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip),
        ],
        check=True,
    )  # fmt: skip
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(20),
        transition=TransitionType.CUT,
        auto_resolution=False,
        target_resolution=LANDSCAPE,
        normalize_clip_audio=False,
        title_screens=TitleScreenSettings(year=2024, title_duration=2.0),
    )
    film = VideoAssembler(settings).assemble_with_titles(
        [AssemblyClip(path=clip, duration=4.0, asset_id="talking")], tmp_path / "film.mp4"
    )
    raw = subprocess.run(  # noqa: S603, S607
        ["ffmpeg", "-v", "error", "-i", str(film), "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
        capture_output=True,
        check=True,
    ).stdout
    sound = np.frombuffer(raw, np.float32)

    def level(start: float, end: float) -> float:
        return float(np.sqrt(np.mean(sound[int(start * 48000) : int(end * 48000)] ** 2)))

    # 2 s of title, 2.5 s of the clip (the title and the ending have the rest), 2.5 s of ending.
    assert len(sound) / 48000 == pytest.approx(7.0, abs=0.1)
    ending = 4.5
    clip_level = level(3.0, 4.0)
    assert level(ending + 0.05, ending + 0.45) == pytest.approx(clip_level, rel=0.05)
    assert level(ending + 0.75, ending + 0.95) < 0.5 * clip_level
    assert level(ending + 1.1, ending + 2.4) < 0.01 * clip_level
