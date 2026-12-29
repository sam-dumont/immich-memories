"""On an Intel GPU, every path that can use it does: QSV and VAAPI encode, Vulkan titles,
libplacebo tone mapping, and the hardware encode looks like the software one.

Opt-in, because only a host with an Intel GPU (Tiger Lake / Gen12 or newer, Arc included)
can pass it: set TEST_INTEL_GPU=1 and run `make test-intel-gpu`. The host
needs /dev/dri, FFmpeg and the packages the app image carries for Intel: the iHD driver
(intel-media-va-driver), the oneVPL runtime (libmfx-gen1.2) and mesa-vulkan-drivers. Everywhere else these tests skip. They run sealed, like the
unit suite: nothing here reads the account's own config.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
from pathlib import Path

import pytest

from immich_memories.processing import gpu_transfer
from tests.integration.conftest import requires_ffmpeg

# Taken before the suite's autouse fixture pins the probe's answer to "keep the CPU".
_REAL_GPU_TRANSFER_PROBE = gpu_transfer.gpu_transfer_works

pytestmark = [
    pytest.mark.intel_gpu,
    requires_ffmpeg,
    pytest.mark.skipif(
        os.environ.get("TEST_INTEL_GPU") != "1",
        reason="needs an Intel GPU: set TEST_INTEL_GPU=1 on a host that has one",
    ),
]

# A visually lossless hardware encode of the same frames scores far above this against
# libx265; a broken upload or colour path (green frames, swapped planes) scores far below.
_MIN_SSIM = 0.95


@pytest.fixture
def fresh_probe():
    from immich_memories.processing.hardware_detection import _cached_hardware_detection

    _cached_hardware_detection.forget(hits=True)
    yield
    _cached_hardware_detection.forget(hits=True)


@pytest.mark.parametrize("backend", ["qsv", "vaapi"])
def test_both_intel_paths_encode_h264_and_hevc(backend: str, fresh_probe) -> None:
    from immich_memories.processing.hardware import detect_hardware_acceleration

    caps = detect_hardware_acceleration(backend)

    assert caps.backend.value == backend, f"{backend} did not encode here; see the log"
    assert caps.supports_h264_encode
    assert caps.supports_h265_encode


def test_auto_detection_takes_quick_sync(fresh_probe) -> None:
    from immich_memories.processing.hardware import detect_hardware_acceleration

    assert detect_hardware_acceleration("auto").backend.value == "qsv"


def test_title_kernels_start_on_vulkan() -> None:
    from immich_memories.titles.kernel_backend_probe import gpu_backend, kernel_library_installed

    if not kernel_library_installed():
        pytest.fail("the title kernel library is missing: run `make dev-test-integration`")
    backend, failures = gpu_backend(platform.system())

    assert backend == "Vulkan", failures


def test_libplacebo_tone_mapping_matches_zscale() -> None:
    _REAL_GPU_TRANSFER_PROBE.cache_clear()

    assert _REAL_GPU_TRANSFER_PROBE()


def _run(command: list[str]) -> str:
    """Run FFmpeg and return what it said; a failure shows its words, not only its exit code."""
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, (
        f"FFmpeg exited {result.returncode}: {' '.join(command)}\n{result.stderr[-3000:]}"
    )
    return result.stderr


def _encode(device: list[str], encoder_args: list[str], output: Path) -> None:
    source = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=4"]
    _run(["ffmpeg", "-v", "warning", "-y", *device, *source, *encoder_args, "-an", str(output)])


def _ssim(reference: Path, candidate: Path) -> float:
    said = _run(
        ["ffmpeg", "-v", "info", "-i", str(candidate), "-i", str(reference),
         "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-"]
    )  # fmt: skip
    match = re.search(r"All:([0-9.]+)", said)
    assert match, said[-500:]
    return float(match.group(1))


def test_hardware_hevc_matches_the_software_encode(tmp_path: Path, fresh_probe) -> None:
    from immich_memories.processing.hardware import (
        detect_hardware_acceleration,
        get_ffmpeg_encoder,
    )
    from immich_memories.processing.hardware_encode import device_args, upload_filter

    caps = detect_hardware_acceleration("auto")
    encoder, args = get_ffmpeg_encoder(caps, "h265", "balanced")
    backend = caps.backend.value
    assert backend in {"qsv", "vaapi"}, f"no Intel encoder here (detected {backend})"
    hardware, software = tmp_path / "hardware.mp4", tmp_path / "software.mp4"

    _encode(
        device_args(backend),
        ["-vf", upload_filter(backend, "yuv420p"), "-c:v", encoder, *args],
        hardware,
    )
    _encode([], ["-pix_fmt", "yuv420p", "-c:v", "libx265", "-preset", "fast"], software)

    assert _ssim(software, hardware) >= _MIN_SSIM


def test_quick_sync_keeps_going_in_4k_hdr(tmp_path: Path) -> None:
    from immich_memories.processing.hardware_encode import device_args, upload_filter

    _run(
        ["ffmpeg", "-v", "warning", "-y", *device_args("qsv"),
         "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30:duration=2",
         "-vf", upload_filter("qsv", "p010le"), "-c:v", "hevc_qsv", "-global_quality", "22",
         str(tmp_path / "4k.mp4")]
    )  # fmt: skip


@pytest.mark.parametrize("encoder", ["h264_qsv", "hevc_qsv"])
def test_the_hardware_check_sees_an_upload_that_runs_out_of_frames(
    encoder: str, monkeypatch
) -> None:
    from immich_memories.processing import hardware_encode
    from immich_memories.processing.hardware import probe_ffmpeg_encode

    assert probe_ffmpeg_encode(["-c:v", encoder], upload="qsv")

    # What the app gave it before: enough for a check of one frame, too few for a film.
    monkeypatch.setattr(hardware_encode, "QSV_UPLOAD_FRAMES", 8)
    assert not probe_ffmpeg_encode(["-c:v", encoder], upload="qsv")
