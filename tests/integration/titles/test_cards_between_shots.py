"""Month cards over the shots beside them, assembled into a film in every transfer and shape.

Each shot is one colour of light with a pattern in it, so a frame says which shot it shows, and
a frame of white, of black or of neither shot shows up as a brightness no shot has.

Run: make test-integration-titles
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from itertools import repeat
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import HdrTransfer, OutputCodec
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.soft_look import SoftLook
from immich_memories.processing.video_assembler import VideoAssembler
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg, pytest.mark.xdist_group("ffmpeg")]

_FPS = 30
_SHAPES = {"landscape": (480, 270), "portrait": (270, 480), "square": (360, 360)}
# How light the two shots are, as shares of the luma range: under each transfer's own white.
_LIGHTS = {"sdr": (0.3, 0.6), "hlg": (0.25, 0.5), "pq": (0.2, 0.4)}
_CARD = 2.0


def _plan(transfer: str):
    plan = standalone_assembly_encoding_plan(16)
    if transfer == "sdr":
        return plan
    return replace(
        plan,
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "12", "-x265-params", "log-level=error"),
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )


def _shot(path: Path, size: tuple[int, int], transfer: str, light: float) -> Path:
    """Three seconds of bars around one brightness, sliding sideways."""
    layout, top = ("yuv420p", 255) if transfer == "sdr" else ("yuv420p10le", 1023)
    codec = ["-c:v", "libx264", "-qp", "4"]
    if transfer != "sdr":
        codec = ["-c:v", "libx265", "-crf", "6", "-x265-params", "log-level=error"]
    subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", f"color=c=gray:s={size[0]}x{size[1]}:r={_FPS}:d=3,format={layout},"
            f"geq=lum='{top}*({light}+0.08*(2*gt(mod(X+T*60,40),20)-1))':cb={(top + 1) // 2}"
            f":cr={(top + 1) // 2}{get_colorspace_filter(transfer)}:range=tv",
            *codec, str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def _luma(path: Path, size: tuple[int, int]) -> np.ndarray:
    """Every frame's luma as a share of the range."""
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
            "-vf", "format=yuv420p10le,extractplanes=y",
            "-f", "rawvideo", "-pix_fmt", "gray10le", "pipe:1",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, "<u2").reshape(-1, size[1], size[0]).astype(np.float32) / 1023


def _light_beside_the_words(film: np.ndarray) -> np.ndarray:
    """How light each frame is in its top and bottom sixths, where a card has no words.

    The average, not the median: a narrow frame holds a part of a bar more on one side, and the
    median jumps from the dark bars to the light ones as they slide.
    """
    sixth = film.shape[1] // 6
    return (film[:, :sixth].mean((1, 2)) + film[:, -sixth:].mean((1, 2))) / 2


def _film(tmp_path: Path, size: tuple[int, int], transfer: str, colour: str) -> np.ndarray:
    clips = [
        AssemblyClip(
            path=_shot(tmp_path / f"{month}.mp4", size, transfer, light),
            duration=3.0,
            date=f"2024-{month:02d}-10",
            asset_id=f"shot-{month}",
        )
        for month, light in zip((1, 5), _LIGHTS[transfer], strict=True)
    ]
    settings = AssemblySettings(
        encoding_plan=_plan(transfer),
        transition=TransitionType.SMART,
        auto_resolution=False,
        target_resolution=size,
        normalize_clip_audio=False,
        soft_look=SoftLook() if colour == "blur" else None,
        title_screens=TitleScreenSettings(
            year=2024, title_duration=2.0, month_divider_duration=_CARD, fade_color=colour
        ),
    )
    out = tmp_path / colour
    out.mkdir()
    return _luma(VideoAssembler(settings).assemble_with_titles(clips, out / "film.mp4"), size)


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_a_card_goes_from_one_shot_to_the_next_and_through_no_colour(
    tmp_path: Path, monkeypatch, shape: str, transfer: str
) -> None:
    monkeypatch.setenv("IMMICH_FORCE_CPU", "1")
    size, (dark, bright) = _SHAPES[shape], _LIGHTS[transfer]
    film = _film(tmp_path, size, transfer, "blur")
    plain = _film(tmp_path, size, transfer, "white")
    assert len(film) == len(plain)

    typical = _light_beside_the_words(film)
    # Behind a card a picture is a quarter darker; nothing is ever lighter than the light shot.
    assert typical.max() < bright + 0.12
    assert typical.min() > dark * 0.55
    assert _light_beside_the_words(plain).max() > typical.max()

    # The card's dissolve: from the dark shot's light to the light shot's, once.
    before = int(np.flatnonzero(typical > (dark + bright) / 2 * 0.85)[0])
    around = typical[before - _FPS : before + _FPS]
    assert np.diff(around).min() > -0.03 and around[-1] > around[0] + 0.1

    # Its words are the lightest thing on it, and the shots' bars are gone behind them.
    card = film[before - 5]
    middle = card[size[1] // 3 : 2 * size[1] // 3]
    assert middle.max() > typical[before - 5] + 0.12
    edge = card[: size[1] // 6]
    assert edge.std() < 0.35 * 0.08


def test_words_stay_readable_over_a_picture_that_is_white(tmp_path: Path) -> None:
    from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator

    width, height = _SHAPES["landscape"]
    generator = TitleScreenGenerator(
        config=TitleScreenConfig(
            resolution_width=width, resolution_height=height, fps=_FPS, fade_color="blur"
        ),
        output_dir=tmp_path,
    )
    # What `Backdrops` makes of a white picture.
    sky = np.full((height, width, 3), 0.74, np.float32)
    card = generator.generate_picture_card(generator.month_words(3), lambda: repeat(sky, 60))
    frame = _luma(card.path, (width, height))[int(card.duration * _FPS / 2)]
    # White on it, and the shadow around the letters is darker than the sky.
    assert frame.max() > np.median(frame) + 0.15
    assert frame.min() < np.median(frame) - 0.05
