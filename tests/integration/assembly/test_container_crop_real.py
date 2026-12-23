"""A clip whose container crops it is framed the same on every decode path (#3247).

iPhone clips store 1440x1920 and show 1308x1744 of it. The clip is decoded in software and on
whatever hardware this machine has, and compared with the same picture stored without a border.
The app image and the CUDA image share one FFmpeg, and CI also runs this file on that one
(`make test-integration-audio-mixing-image-ffmpeg`).
"""

from __future__ import annotations

import pytest
from scripts import verify_container_crop

from immich_memories.processing.ffmpeg_runner import ffmpeg_major_version
from immich_memories.processing.hardware import detect_hardware_acceleration
from immich_memories.processing.probe_cache import ProbeCache
from tests.integration.conftest import requires_ffmpeg

pytestmark = [
    pytest.mark.integration,
    requires_ffmpeg,
    pytest.mark.skipif(
        ffmpeg_major_version() < 7, reason="FFmpeg before 7.1 ignores a container crop"
    ),
]


def test_the_probe_reports_the_picture_a_decode_gives(tmp_path):
    cropped, _ = verify_container_crop.write_clips(tmp_path, "hevc")

    probe = ProbeCache().get(cropped)

    assert (probe.width, probe.height) == verify_container_crop.SHOWN
    assert probe.container_crop


def test_every_decode_path_frames_a_cropped_clip_the_same(tmp_path):
    results = verify_container_crop.framings(tmp_path, detect_hardware_acceleration())

    assert results
    assert [result for result in results if not result.same] == []


def test_a_clip_framed_without_its_crop_is_caught(tmp_path):
    """The comparison above means something: the uncropped picture is far outside it."""
    cropped, plain = verify_container_crop.write_clips(tmp_path, "h264")
    uncropped = tmp_path / "uncropped.mp4"
    uncropped.write_bytes(cropped.read_bytes().replace(b"clap", b"free"))
    canvas = (1080, 1920)
    _, right = verify_container_crop.decoded(plain, "sdr", canvas, None)
    _, wrong = verify_container_crop.decoded(uncropped, "sdr", canvas, None)

    assert abs(wrong - right).mean() > 2 * verify_container_crop.TOLERANCE
