"""A video cut's margin sound holds what its picture plays, wherever the cut really starts (#2474).

A stream-copied segment opens on the keyframe before its window, so its picture and
sound begin up to a GOP early. The margin sound reaches back far enough to hold
that, and the picture's sound is found in it by its content, to the millisecond.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from immich_memories.config.loader import Config
from immich_memories.processing.clips import extract_clip
from immich_memories.processing.margin_sound import (
    extract_margin_sound,
    locate_picture_sound,
    margin_start,
)
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]


def _video(path: Path, gop: int) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=30:duration=12",
         "-f", "lavfi", "-i", "anoisesrc=d=12:c=pink:r=48000:a=0.3",
         "-c:v", "libx264", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
         "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _first_keyframe_at_or_before(path: Path, second: float) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
         "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return max(t for t in map(float, out.replace(",", " ").split()) if t <= second + 1e-6)


def _audio_lead(segment: Path) -> float:
    """How much earlier than its first frame a copied segment's sound starts."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time",
         "-of", "csv=p=0", str(segment)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    starts = dict(line.split(",")[:2] for line in out.split())
    return float(starts["video"]) - float(starts["audio"])


@pytest.mark.parametrize(
    ("gop", "start"),
    # A cut from the very first frame keeps the encoder's priming at the head of its
    # sound, which the margin sound decodes past: its picture's sound starts before it.
    [(30, 5.3), (60, 5.3), (30, 0.0)],
    ids=["1s-gop", "2s-gop", "from-the-first-frame"],
)
def test_a_copied_cut_is_found_in_its_margin_sound(tmp_path: Path, gop: int, start: float) -> None:
    source = _video(tmp_path / "source.mp4", gop)
    end = start + 3.0
    segment = extract_clip(source, start, end, config=Config(), scratch_dir=tmp_path)
    margins = extract_margin_sound(source, start, end, segment)
    assert margins is not None

    located = locate_picture_sound(margins, ["-i", str(segment)], end - start)

    assert located is not None
    before, after = located
    # The picture's sound starts where the copied cut does: on its keyframe, give or take
    # the audio packet it opens on, exactly as the segment itself plays it.
    played_from = _first_keyframe_at_or_before(source, start) - _audio_lead(segment)
    assert margin_start(start) + before == pytest.approx(played_from, abs=0.025)
    assert after > 0.7


def test_a_video_without_sound_keeps_no_margin_sound(tmp_path: Path) -> None:
    silent = tmp_path / "silent.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=30:duration=4",
         "-c:v", "libx264", str(silent)],
        check=True,
    )  # fmt: skip
    assert extract_margin_sound(silent, 1.0, 3.0, tmp_path / "seg.mp4") is None
