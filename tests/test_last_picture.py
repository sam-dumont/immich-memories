"""The ending over a film's own pictures: sharp first, then out of focus and a quarter darker."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.processing import ffmpeg_runner
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.clip_probing import probe_format_duration
from immich_memories.processing.encoding_plan import HdrTransfer, OutputCodec
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.title_inserter import TitleInserter
from immich_memories.titles.ending_service import EndingService
from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator
from immich_memories.titles.last_picture import LastPicture
from immich_memories.titles.styles import get_style_for_mood

WIDTH, HEIGHT = 360, 640
FRAMES = 75


def _picture() -> np.ndarray:
    """Coloured blocks with hard edges: a blur shows on every one of them."""
    blocks = np.random.default_rng(4).integers(30, 225, (16, 9, 3), np.uint8)
    return cv2.resize(blocks, (WIDTH, HEIGHT), interpolation=cv2.INTER_NEAREST)


def _flat(picture: np.ndarray, *, ten_bit: bool = False) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
         f"{WIDTH}x{HEIGHT}", "-i", "-", "-pix_fmt", "yuv420p10le" if ten_bit else "yuv420p",
         "-f", "rawvideo", "-"],
        input=picture.tobytes(), check=True, capture_output=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, "<u2" if ten_bit else "u1")


def _seen(flat: np.ndarray) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s",
         f"{WIDTH}x{HEIGHT}", "-i", "-", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        input=flat.tobytes(), check=True, capture_output=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH, 3)


def test_the_picture_stays_sharp_for_the_first_third():
    picture = _flat(_picture())
    ending = LastPicture(WIDTH, HEIGHT, HdrTransfer.NONE)

    assert all(ending.draw(picture, at / FRAMES) is picture for at in range(int(0.35 * FRAMES)))
    assert not np.array_equal(ending.draw(picture, 0.7), picture)


@pytest.mark.parametrize("progress", [0.5, 0.65, 0.8, 0.98])
def test_the_blur_grows_and_the_light_goes_down_as_agreed(progress):
    picture = _picture()
    way = (progress - 0.35) / 0.65
    way = way * way * (3 - 2 * way)
    sigma = 60 / 1080 * WIDTH * way**1.5
    expected = cv2.GaussianBlur(picture, (0, 0), sigma).astype(float) * (1 - 0.25 * way)

    drawn = _seen(LastPicture(WIDTH, HEIGHT, HdrTransfer.NONE).draw(_flat(picture), progress))

    inside = (slice(60, -60), slice(60, -60))
    assert np.abs(drawn[inside] - expected[inside]).mean() < 3


@pytest.mark.parametrize("transfer", [HdrTransfer.HLG, HdrTransfer.PQ])
def test_an_hdr_ending_gets_darker_too_but_black_stays_black(transfer):
    ending = LastPicture(WIDTH, HEIGHT, transfer)
    luma = WIDTH * HEIGHT
    grey = np.concatenate([np.full(luma, 500), np.full(luma // 2, 512)]).astype("<u2")
    black = np.concatenate([np.full(luma, 64), np.full(luma // 2, 512)]).astype("<u2")

    levels = [int(ending.draw(grey, at)[:luma].mean()) for at in (0.3, 0.5, 0.7, 0.9, 1.0)]

    assert levels[0] == 500 and all(one > other for one, other in pairwise(levels))
    # A share of the light, which is far less than the same share of PQ's code.
    assert levels[-1] == (391 if transfer is HdrTransfer.HLG else pytest.approx(436, abs=25))
    assert np.abs(ending.draw(grey, 1.0)[luma:].astype(int) - 512).max() <= 1
    assert np.abs(ending.draw(black, 1.0)[:luma].astype(int) - 64).max() <= 1


@pytest.mark.parametrize("transfer", [HdrTransfer.NONE, HdrTransfer.HLG, HdrTransfer.PQ])
def test_the_ending_is_a_whole_clip_that_follows_the_last_one(tmp_path: Path, transfer):
    hdr = transfer is not HdrTransfer.NONE
    layout = "yuv420p10le" if hdr else "yuv420p"
    plan = replace(standalone_assembly_encoding_plan(12), target_transfer=transfer)
    if hdr:
        plan = replace(
            plan, codec=OutputCodec.H265, encoder="libx265", pixel_format=layout,
            encoder_args=("-preset", "ultrafast", "-crf", "12"),
        )  # fmt: skip
    last = tmp_path / "last.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", layout, "-s",
         f"{WIDTH}x{HEIGHT}", "-r", "30", "-i", "-", "-c:v", "libx265" if hdr else "libx264",
         "-crf", "10", "-pix_fmt", layout, str(last)],
        input=_flat(_picture(), ten_bit=hdr).tobytes() * 30, check=True, capture_output=True,
    )  # fmt: skip
    out = tmp_path / "ending.mp4"

    EndingService(get_style_for_mood("calm", randomize=False)).create_from_clip(
        last, out, "blur", WIDTH, HEIGHT, ENDING_SECONDS, 30, plan
    )

    def frames(film: Path) -> np.ndarray:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(film), "-f", "rawvideo", "-"],
            check=True, capture_output=True,
        ).stdout  # fmt: skip
        whole = np.frombuffer(raw, "<u2" if hdr else "u1").reshape(-1, HEIGHT * WIDTH * 3 // 2)
        return whole[:, : HEIGHT * WIDTH].astype(float) * (1 if hdr else 4)

    drawn, before = frames(out), frames(last)[-1]
    assert len(drawn) == FRAMES
    apart = [np.abs(frame - before).mean() for frame in drawn]
    assert max(apart[:24]) < 12
    assert apart[40] > 2 * max(apart[:24]) and apart[-1] > apart[40]
    light = drawn.mean(axis=1)
    assert all(after < now + 0.5 for now, after in pairwise(light[24:]))


def test_an_ending_that_cannot_be_read_says_so(tmp_path: Path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a film")

    with pytest.raises((RuntimeError, ValueError, OSError)):
        EndingService(get_style_for_mood("calm", randomize=False)).create_from_clip(
            broken, tmp_path / "out.mp4", "blur", WIDTH, HEIGHT, 2.5, 30,
            standalone_assembly_encoding_plan(),
        )  # fmt: skip


# Stands in for FFmpeg on the PATH: breaks one side of the ending over the last picture, and is
# the real one for everything else, the plain ending's frames (rgb24) included.
_BREAKS = """#!/bin/sh
case "$*" in
  *"{side}"*) {does};;
esac
exec {real} "$@"
"""


@pytest.mark.parametrize("side", ["pipe:1", "yuv420p -s"], ids=["reading", "encoding"])
@pytest.mark.parametrize("does", ["exec sleep 60", "echo no such codec >&2; exit 1"])
def test_an_ending_that_hangs_or_fails_gives_way_to_a_plain_one(
    tmp_path: Path, monkeypatch, caplog, side, does
):
    last = tmp_path / "last.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={WIDTH}x{HEIGHT}:r=30:d=1",
         "-pix_fmt", "yuv420p", str(last)],
        check=True,
    )  # fmt: skip
    broken = tmp_path / "bin" / "ffmpeg"
    broken.parent.mkdir()
    broken.write_text(_BREAKS.format(side=side, does=does, real=shutil.which("ffmpeg")))
    broken.chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(ffmpeg_runner, "STALL_SECONDS", 1.0)
    config = TitleScreenConfig(
        fade_color="blur", resolution_width=WIDTH, resolution_height=HEIGHT,
        encoding_plan=standalone_assembly_encoding_plan(),
    )  # fmt: skip

    started = time.monotonic()
    screen = TitleScreenGenerator(config, output_dir=tmp_path).generate_ending_screen(
        content_clip_path=last
    )

    assert time.monotonic() - started < 20
    assert probe_format_duration(screen.path) == pytest.approx(ENDING_SECONDS, abs=0.1)
    [said] = [r.getMessage() for r in caplog.records if "plain one stands in" in r.getMessage()]
    assert ("no progress" if "sleep" in does else "no such codec") in said


@pytest.mark.parametrize(("colour", "shown"), [("blur", 75), ("white", 30)])
def test_the_last_shot_plays_on_at_its_own_speed_until_the_film_ends(tmp_path, colour, shown):
    """Its file holds footage past its window: each frame of the ending is one frame later."""
    source = tmp_path / "source.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x96:r=30:d=4",
         "-vf", "geq=lum='20+N':cb=128:cr=128", "-c:v", "libx264", "-qp", "0", str(source)],
        check=True,
    )  # fmt: skip
    clip = AssemblyClip(source, 2.0, asset_id="last", tail_reach=1.5)
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        title_screens=TitleScreenSettings(fade_color=colour),
    )
    inserter = TitleInserter(settings, FFmpegProber(settings))
    handed: list[Path] = []

    class Screens:
        def generate_ending_screen(self, content_clip_path, frame_progress):
            handed.append(content_clip_path)
            return AssemblyClip(content_clip_path, ENDING_SECONDS)

    film = [clip]
    inserter._generate_ending([clip], film, Screens(), tmp_path, 64, 96, 30, None, None)

    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(handed[0]), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    light = np.frombuffer(raw, np.uint8).reshape(-1, 64 * 96).mean(axis=1)
    assert len(light) == shown
    np.testing.assert_allclose(
        light, light[0] + np.arange(shown) * (light[-1] - light[0]) / (shown - 1), atol=1.5
    )
    assert film[0].duration == 1.0 and film[0].sound_tail == 1.0
