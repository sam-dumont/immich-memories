"""A map host that failed, remembered for an hour: the next film doesn't wait for it again."""

from __future__ import annotations

import logging
import time
from pathlib import Path

__all__ = ["failed_lately", "remember_failure"]

logger = logging.getLogger(__name__)

_NOT_AGAIN_FOR_S = 3_600.0
# Beside the ground all maps share: a host that failed one of them is not waited for again.
GROUND_FAILED = "ground.failed"


def failed_lately(file: Path) -> bool:
    try:
        age = time.time() - file.stat().st_mtime
    except OSError:
        return False
    return abs(age) < _NOT_AGAIN_FOR_S


def remember_failure(file: Path) -> None:
    try:
        file.touch()
    except OSError:
        logger.debug("The failure of a map server could not be kept", exc_info=True)
