"""Whether this machine's FFmpeg can put HDR pictures and videos in a film."""

from __future__ import annotations

import shutil

from immich_memories.preflight import CheckResult, CheckStatus


def check_ffmpeg() -> CheckResult:
    """Warn of an FFmpeg without zscale. Never an error: films without HDR don't need it."""
    from immich_memories.processing.hdr_utilities import check_zscale_available, how_to_get_zscale

    if shutil.which("ffmpeg") is None:
        return CheckResult(
            "FFmpeg", CheckStatus.WARNING, "Not on the PATH: no film can be made", None
        )
    if check_zscale_available():
        return CheckResult("FFmpeg", CheckStatus.OK, "Converts HDR")
    return CheckResult(
        "FFmpeg",
        CheckStatus.WARNING,
        "Has no zscale filter: HDR videos, which iPhones record, can't be in a film",
        how_to_get_zscale(),
    )
