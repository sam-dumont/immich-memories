"""A title drawn over an HDR clip without a GPU keeps the clip's own values, in ten bits."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.hdr_utilities import WHITE_10BIT, get_colorspace_filter
from immich_memories.processing.picture_mix import as_ordinary_rgb
from immich_memories.titles.cpu_video import create_title_video
from immich_memories.titles.encoding import standalone_title_encoding_plan
from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator
from immich_memories.titles.rendering_service import RenderingService
from immich_memories.titles.styles import TitleStyle

WIDTH, HEIGHT, FPS = 320, 180, 10


def _plan(transfer: str) -> EncodingPlan:
    if transfer == "sdr":
        return standalone_title_encoding_plan()
    return replace(
        standalone_title_encoding_plan(),
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "2", "-x265-params", "log-level=error"),
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )


def _grey_clip(path: Path, transfer: str, code: int) -> Path:
    """Half a second of one grey, `code` on the 10-bit scale, tagged as the film is."""
    layout = "yuv420p" if transfer == "sdr" else "yuv420p10le"
    value, neutral = (code // 4, 128) if transfer == "sdr" else (code, 512)
    codec = "libx264" if transfer == "sdr" else "libx265"
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS}:d=0.5",
            "-vf", f"format={layout},lutyuv=y={value}:u={neutral}:v={neutral}"
            f"{get_colorspace_filter(transfer)}:range=tv",
            "-c:v", codec, "-crf", "4", str(path),
        ],
        check=True, timeout=30,
    )  # fmt: skip
    return path


def _luma(path: Path) -> np.ndarray:
    raw = subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
            "-vf", "format=yuv420p10le,extractplanes=y",
            "-f", "rawvideo", "-pix_fmt", "gray10le", "pipe:1",
        ],
        capture_output=True, check=True, timeout=30,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, "<u2").reshape(-1, HEIGHT, WIDTH).astype(np.float32)


def _opening(
    tmp_path: Path, transfer: str, clip: Path | None, *, moving: bool = False
) -> np.ndarray:
    service = RenderingService(
        TitleScreenConfig(use_gpu_rendering=False, encoding_plan=_plan(transfer))
    )
    return _luma(
        service.create_title_video(
            "Summer",
            None,
            TitleStyle(name="test", animation_preset="slow_fade"),
            tmp_path / "title.mp4",
            width=WIDTH,
            height=HEIGHT,
            duration=3.0,
            fps=FPS,
            animated_background=moving,
            fade_from_white=moving,
            content_clip_path=clip,
            content_continues=True,
        )
    )


@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_a_moving_opening_fades_from_white_and_returns_to_the_clip(
    tmp_path: Path, transfer: str
) -> None:
    frames = _opening(
        tmp_path, transfer, _grey_clip(tmp_path / "grey.mp4", transfer, 520), moving=True
    )

    assert len(frames) == 30
    white = 940 if transfer == "sdr" else WHITE_10BIT[transfer]
    assert frames[0].mean() == pytest.approx(white, abs=5)
    beside_the_words = frames[:, 80:100, 20:40].mean(axis=(1, 2))
    assert beside_the_words[15] < 500
    assert beside_the_words[-1] == pytest.approx(520, abs=10)


@pytest.mark.parametrize("clip", [None, "missing.mp4"])
def test_an_unreadable_clip_leaves_a_still_behind_the_words(
    tmp_path: Path, clip: str | None
) -> None:
    frames = _opening(tmp_path, "sdr", tmp_path / clip if clip else None, moving=True)

    assert len(frames) == 30
    # After the opening fade and above the letters, nothing moves.
    assert np.ptp(frames[10:, :20].mean(axis=(1, 2))) < 3


@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_a_lost_last_clip_still_gets_the_plain_ending(tmp_path: Path, transfer: str) -> None:
    config = TitleScreenConfig(
        use_gpu_rendering=False,
        resolution_width=WIDTH,
        resolution_height=HEIGHT,
        fps=FPS,
        fade_color="white",
        encoding_plan=_plan(transfer),
    )
    generator = TitleScreenGenerator(config=config, output_dir=tmp_path)
    ending = generator.generate_ending_screen(content_clip_path=tmp_path / "missing.mp4")
    frames = _luma(ending.path)

    assert len(frames) == int(config.ending_duration * FPS)
    assert frames[-1].mean() == pytest.approx(WHITE_10BIT[transfer], abs=6)


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_the_picture_darkens_as_ordinary_video_does(tmp_path: Path, transfer: str) -> None:
    frames = _opening(tmp_path, transfer, _grey_clip(tmp_path / "grey.mp4", transfer, 560))

    assert len(frames) == 30

    def ordinary(code: float) -> float:
        grey = np.full((1, 1, 3), (code - 64) / 876, np.float32)
        return float(as_ordinary_rgb(grey, transfer).mean())

    # 0.15 of the way from black to white; the lift is small beside the text.
    beside_the_text = ordinary(frames[15][80:100, 20:40].mean())
    assert ordinary(560) - 0.15 < beside_the_text < ordinary(560) - 0.15 + 0.07
    # The text is at 300 nits in both: a touch lighter than the film's white, at 573 and 721.
    assert frames[15].max() == pytest.approx({"pq": 608, "hlg": 776}[transfer], abs=8)


def test_an_sdr_film_keeps_its_picture_at_forty_percent(tmp_path: Path) -> None:
    frames = _opening(tmp_path, "sdr", _grey_clip(tmp_path / "grey.mp4", "sdr", 64 + 600))

    assert frames[15][:20, :20].mean() == pytest.approx(64 + 0.4 * 600, abs=6)
    assert frames[15].max() > 900


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
@pytest.mark.parametrize("colour", ["white", "black"])
def test_both_fades_reach_the_films_own_edge_colour(
    tmp_path: Path, transfer: str, colour: str
) -> None:
    ramp = np.repeat(np.linspace(0.30, 0.45, WIDTH, dtype=np.float32)[None, :, None], HEIGHT, 0)
    frames = _luma(
        create_title_video(
            "Summer",
            None,
            TitleStyle(name="test"),
            tmp_path / "title.mp4",
            width=WIDTH,
            height=HEIGHT,
            duration=3.0,
            fps=FPS,
            fade_from_white=True,
            fade_to_white=True,
            fade_color=colour,
            background_image=np.repeat(ramp, 3, 2),
            encoding_plan=_plan(transfer),
            frame_transfer=HdrTransfer(transfer),
        )
    )

    edge = WHITE_10BIT[transfer] if colour == "white" else 64
    assert np.abs(frames[0] - edge).max() <= 2
    # The last frame is one short of the full fade, as a film's cut to it expects. A 15th of the
    # picture is a 9th of PQ's codes, which has more of them in the dark.
    held = frames[12][:20].mean()
    assert abs(frames[-1][:20].mean() - edge) < 0.12 * abs(held - edge) + 2
    # Between them the picture is untouched, and smooth: 8-bit values would skip codes.
    row = np.median(frames[12][:20], axis=0)
    assert row[0] == pytest.approx(64 + 0.30 * 876, abs=2)
    assert row[-1] == pytest.approx(64 + 0.45 * 876, abs=2)
    assert np.abs(np.diff(row)).max() <= 2
    assert len(np.unique(row)) > 100
