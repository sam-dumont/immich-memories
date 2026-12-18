"""Preflight says what an Intel Mac's reduced install leaves out, and catches Rosetta."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from immich_memories.preflight import CheckStatus
from immich_memories.preflight_platform import platform_rows


def _rows(system: str, machine: str, *, translated: bool = False):
    # WHY: the host's platform is the input; only the platform probes are replaced.
    with (
        patch("immich_memories.preflight_platform.sys.platform", system),
        patch("immich_memories.preflight_platform.platform.machine", return_value=machine),
        patch("immich_memories.preflight_platform._under_rosetta", return_value=translated),
    ):
        return platform_rows()


def test_intel_mac_warns_about_the_reduced_install() -> None:
    [row] = _rows("darwin", "x86_64")
    details = row.details or ""

    assert row.status is CheckStatus.WARNING
    assert row.message == "Intel Mac: reduced install"
    assert "metadata only" in details
    assert "ONNX Runtime" in details
    assert "/docs/run/docker" in details


def test_rosetta_python_on_apple_silicon_says_to_use_arm64() -> None:
    [row] = _rows("darwin", "x86_64", translated=True)

    assert row.status is CheckStatus.WARNING
    assert "Rosetta" in row.message
    assert "arm64 Python" in (row.details or "")


@pytest.mark.parametrize(
    ("system", "machine"),
    [("darwin", "arm64"), ("linux", "x86_64"), ("linux", "aarch64")],
)
def test_supported_platforms_add_no_row(system: str, machine: str) -> None:
    assert _rows(system, machine) == []


def test_rosetta_probe_reads_sysctl() -> None:
    from immich_memories import preflight_platform

    class Answer:
        stdout = "1\n"

    # WHY: sysctl's answer is the input; a Linux runner has no such key.
    with patch.object(preflight_platform.subprocess, "run", return_value=Answer()):
        assert preflight_platform._under_rosetta() is True
    # WHY: a host where sysctl can't run at all.
    with patch.object(preflight_platform.subprocess, "run", side_effect=OSError):
        assert preflight_platform._under_rosetta() is False
