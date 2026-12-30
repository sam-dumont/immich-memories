"""The fades of a finished HDR film, assembled from its clips: the dip between two shots and the
ending, frame for frame as light and as coloured as in the standard film of the same pictures.

Run: make test-integration-titles
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.picture_mix import Ordinary
from immich_memories.processing.video_assembler import VideoAssembler
from tests.integration.conftest import requires_ffmpeg
from tests.test_picture_mix import _bars

pytestmark = [pytest.mark.integration, requires_ffmpeg]

_SIZE, _FPS = (320, 180), 30
_LUMA = _SIZE[0] * _SIZE[1]
_DARK, _LIGHT, _BLUE, _YELLOW = (34, 26, 40), (226, 220, 200), (30, 60, 160), (225, 185, 40)
_X265 = ("-preset", "ultrafast", "-crf", "4", "-x265-params", "log-level=error")
_TITLE = 2.0
# How far a frame may be from the standard film's, of 255: as a whole, and at nearly every point.
# Both are encoded with a loss, and the standard one in whole steps of eight bits.
_AS_A_WHOLE, _AT_A_POINT = 3, 5


def _plan(transfer: str) -> EncodingPlan:
    plan = standalone_assembly_encoding_plan(4)
    if transfer == "sdr":
        return plan
    return replace(
        plan,
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=_X265,
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )


def _shot(path: Path, one: tuple, other: tuple, transfer: str) -> AssemblyClip:
    """Four seconds of two colours side by side, with sound."""
    hdr = transfer != "sdr"
    layout = "yuv420p10le" if hdr else "yuv420p"
    frame = _bars(one, other, _SIZE, transfer if hdr else None)
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", layout,
            "-s", f"{_SIZE[0]}x{_SIZE[1]}", "-r", str(_FPS), "-i", "pipe:0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-vf", f"format={layout}{get_colorspace_filter(transfer)}:range=tv",
            *(("-c:v", "libx265", *_X265) if hdr else ("-c:v", "libx264", "-crf", "4")),
            "-c:a", "aac", "-shortest", str(path),
        ],
        input=frame.tobytes() * (4 * _FPS), check=True,
    )  # fmt: skip
    return AssemblyClip(path=path, duration=4.0, asset_id=path.stem)


def _film(folder: Path, transfer: str, colour: str) -> np.ndarray:
    """The film's frames after its title, in the standard film's codes."""
    folder.mkdir()
    settings = AssemblySettings(
        encoding_plan=_plan(transfer),
        transition=TransitionType.DIP,
        auto_resolution=False,
        target_resolution=_SIZE,
        normalize_clip_audio=False,
        title_screens=TitleScreenSettings(year=2024, title_duration=_TITLE, fade_color=colour),
    )
    shots = [
        _shot(folder / "one.mp4", _LIGHT, _DARK, transfer),
        _shot(folder / "two.mp4", _BLUE, _YELLOW, transfer),
    ]
    film = VideoAssembler(settings).assemble_with_titles(shots, folder / "film.mp4")
    layout, pixel = ("yuv420p", "u1") if transfer == "sdr" else ("yuv420p10le", "<u2")
    raw = subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-v", "error", "-i", str(film), "-map", "0:v", "-pix_fmt", layout,
            "-f", "rawvideo", "-",
        ],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    frames = np.frombuffer(raw, pixel).reshape(-1, _LUMA * 3 // 2)[round(_TITLE * _FPS) :]
    if transfer == "sdr":
        return frames.astype(np.float32)
    space = Ordinary(Canvas(*_SIZE, _FPS, transfer=transfer))
    return np.stack([space.there(frame) for frame in frames]).astype(np.float32) / 4


@pytest.fixture(scope="module", params=["white", "black", "blur"])
def standard(request, tmp_path_factory) -> tuple[str, np.ndarray]:
    folder = tmp_path_factory.mktemp("standard")
    return request.param, _film(folder / "film", "sdr", request.param)


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_every_fade_is_as_light_as_in_the_standard_film(tmp_path: Path, standard, transfer: str):
    colour, wanted = standard
    # The dip is there: frames that are neither of the two shots.
    middle = wanted[: -int(ENDING_SECONDS * _FPS), :_LUMA]
    beside = [np.abs(middle - middle[end]).mean(axis=1) for end in (0, -1)]
    assert np.min(beside, axis=0).max() > 5

    seen = _film(tmp_path / "film", transfer, colour)

    assert len(seen) == len(wanted)
    off = seen - wanted
    light = np.abs(off[:, :_LUMA].mean(axis=1))
    points = np.percentile(np.abs(off[:, :_LUMA]), 95, axis=1)
    print(
        colour,
        transfer,
        "whole",
        light.max(),
        light.argmax(),
        "point",
        points.max(),
        points.argmax(),
    )
    assert light.max() <= _AS_A_WHOLE, (light.argmax(), light.max())
    assert points.max() <= _AT_A_POINT, (points.argmax(), points.max())
