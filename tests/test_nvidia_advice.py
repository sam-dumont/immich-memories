"""A failed NVENC or NVDEC run names its real cause.

FFmpeg prints the minimum driver both for an old driver and for a container without
`libnvidia-encode`, and people with a current driver were told to update it. Each test puts
an `ffmpeg` on the PATH that fails the way the NVIDIA loader does in that case.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from immich_memories.processing import hardware, hardware_decode_check, nvidia_advice

MINIMUM = "[h264_nvenc @ 0x1] The minimum required Nvidia driver for nvenc is 530.41.03 or newer"
NO_LIBRARY = f"[h264_nvenc @ 0x1] Cannot load libnvidia-encode.so.1\n{MINIMUM}"
OLD_DRIVER = (
    "[h264_nvenc @ 0x1] Driver does not support the required nvenc API version. "
    f"Required: 12.1 Found: 11.1\n{MINIMUM}"
)
NO_DEVICE = "[h264_nvenc @ 0x1] Cannot load libcuda.so.1\nDevice creation failed: -1."
NO_DECODER = "[h264 @ 0x1] Cannot load libnvcuvid.so.1\n[h264 @ 0x1] Failed loading nvcuvid."


@pytest.fixture
def machine(tmp_path: Path, monkeypatch):
    """A machine whose FFmpeg fails with the given stderr, and its driver version if it has one."""
    # The probe's memory of what it already said belongs to the process.
    monkeypatch.setattr(hardware, "_advice_given", set())
    monkeypatch.setitem(hardware._NVENC_CAUSE, "advice", None)
    monkeypatch.setattr(nvidia_advice, "_KERNEL_MODULE", tmp_path / "no-module")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def tool(name: str, script: str) -> None:
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def build(stderr: str, *, driver: str | None) -> None:
        tool("ffmpeg", f"cat >&2 <<'END'\n{stderr}\nEND\nexit 1")
        tool("nvidia-smi", f"echo {driver}" if driver else "exit 9")
        monkeypatch.setenv("NVIDIA_VISIBLE_DEVICES", "all" if driver else "void")

    return build


def _nvenc_advice(caplog) -> str:
    with caplog.at_level(logging.INFO, logger="immich_memories.processing.hardware"):
        assert hardware.probe_ffmpeg_encode(["-c:v", "h264_nvenc"]) is False
    return caplog.text


def test_a_missing_video_library_is_not_blamed_on_the_driver(machine, caplog) -> None:
    machine(NO_LIBRARY, driver="580.95.05")

    said = _nvenc_advice(caplog)

    assert "libnvidia-encode is missing" in said
    assert "`video` driver capability" in said
    assert nvidia_advice.NVIDIA_DOCS in said
    assert "Update the NVIDIA driver" not in said
    # `preflight` asks after detection, and repeats the same cause.
    assert "libnvidia-encode is missing" in str(hardware.nvenc_capability_hint())


def test_an_old_driver_is_named_with_both_versions(machine, caplog) -> None:
    machine(OLD_DRIVER, driver="470.256.02")

    said = _nvenc_advice(caplog)

    assert "470.256.02" in said
    assert "530.41.03 or newer" in said
    assert "Update the NVIDIA driver" in said
    assert "NVIDIA_DRIVER_CAPABILITIES" not in said


def test_an_old_driver_without_a_named_minimum_gives_the_api_versions(machine, caplog) -> None:
    # Ubuntu 24.04's FFmpeg 6.1 prints "(unknown)" as the minimum driver.
    machine(OLD_DRIVER.replace("530.41.03", "(unknown)"), driver="470.256.02")

    said = _nvenc_advice(caplog)

    assert "470.256.02" in said
    assert "NVENC API 11.1" in said
    assert "needs 12.1" in said


def test_a_container_that_got_no_device_is_told_so(machine, caplog) -> None:
    machine(NO_DEVICE, driver="580.95.05")

    said = _nvenc_advice(caplog)

    assert "found no NVIDIA device" in said
    assert "Update the NVIDIA driver" not in said


def test_a_machine_without_a_card_hears_nothing(machine, caplog) -> None:
    machine(NO_DEVICE, driver=None)

    assert "NVIDIA" not in _nvenc_advice(caplog)


def test_the_driver_version_falls_back_to_the_kernel_module(machine, monkeypatch, tmp_path) -> None:
    machine(OLD_DRIVER, driver=None)
    module = tmp_path / "version"
    module.write_text("NVRM version: NVIDIA UNIX x86_64 Kernel Module  470.256.02  Thu May  2\n")
    monkeypatch.setattr(nvidia_advice, "_KERNEL_MODULE", module)

    assert nvidia_advice.installed_driver() == "470.256.02"


def test_a_missing_decoder_library_is_named_too(machine, caplog) -> None:
    machine(NO_DECODER, driver="580.95.05")

    with caplog.at_level(logging.INFO):
        assert hardware_decode_check._ffmpeg(["-hwaccel", "cuda", "-i", "clip.mp4"]) is None

    assert "libnvcuvid is missing" in caplog.text
    assert "`video` driver capability" in caplog.text
