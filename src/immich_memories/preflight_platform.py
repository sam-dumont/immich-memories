"""Preflight row for a Mac that runs the reduced native install."""

from __future__ import annotations

import platform
import subprocess  # nosec B404 - one fixed sysctl read
import sys

from immich_memories.preflight import CheckResult, CheckStatus

DOCKER_INSTALL_PAGE = "https://sam-dumont.github.io/immich-memories/docs/run/docker"

_OFF_ON_INTEL = (
    "Off here, because ONNX Runtime, PyTorch and MLX publish no Intel Mac builds the app can "
    "use: picture checks, the detectors and the family-viewing pre-screen (pictures are "
    "prepared on metadata only and every one is held to family viewing), Demucs stems, "
    "local MLX models and animated title effects. Rendering, titles, maps, bundled music, "
    "upload and the web UI work. The Docker image runs every feature, rendering on the "
    f"CPU: {DOCKER_INSTALL_PAGE}"
)


def _under_rosetta() -> bool:
    """An x86_64 Python translated on an Apple Silicon Mac."""
    try:
        answer = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
            ["sysctl", "-n", "sysctl.proc_translated"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return answer.stdout.strip() == "1"


def platform_rows() -> list[CheckResult]:
    """Warn on an Intel Mac (reduced install) or an x86_64 Python under Rosetta; nothing elsewhere."""
    if sys.platform != "darwin" or platform.machine() != "x86_64":
        return []
    if _under_rosetta():
        return [
            CheckResult(
                name="Platform",
                status=CheckStatus.WARNING,
                message="x86_64 Python under Rosetta: reduced install on an Apple Silicon Mac",
                details=(
                    "This Mac has Apple Silicon, but this Python runs as Intel code, so the app "
                    "gets the Intel Mac's reduced install. Reinstall with an arm64 Python "
                    "(uv's managed Python is one) for every feature."
                ),
            )
        ]
    return [
        CheckResult(
            name="Platform",
            status=CheckStatus.WARNING,
            message="Intel Mac: reduced install",
            details=_OFF_ON_INTEL,
        )
    ]
