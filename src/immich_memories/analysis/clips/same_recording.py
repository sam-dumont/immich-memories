"""Check whether two video previews that look alike came from the same recording."""

from __future__ import annotations

import logging
import math
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

import numpy as np

from immich_memories.api.access_clients import AccountReadFailed
from immich_memories.api.models import Asset
from immich_memories.processing.playback_keyframes import PlaybackIndex

logger = logging.getLogger(__name__)


class SameRecording:
    """Compare pictures from the two playbacks. Either recording can be silent."""

    def __init__(self, read: Callable[[str, int, int], tuple[bytes, int]]) -> None:
        self._read = read

    def __call__(self, left: Asset, right: Asset) -> bool:
        try:
            first = PlaybackIndex(partial(self._read, left.id))
            second = PlaybackIndex(partial(self._read, right.id))
            duration = min(first.duration, second.duration)
            with tempfile.TemporaryDirectory(prefix="immich-memories-copy-") as folder:
                a = _pictures(first, duration, Path(folder))
                b = _pictures(second, duration, Path(folder))
        except AccountReadFailed:
            raise
        except Exception as error:  # WHY: an unreadable playback only loses this match
            logger.info("Could not compare video copies (%s)", type(error).__name__)
            return False
        if a.shape != b.shape or len(a) < 3:
            return False
        # The background alone can match on a tripod. Subtract each cell's average over
        # time to ask whether what changed in front of it agreed too.
        if not all(map(_alike, a, b)):
            return False
        return _alike(a - a.mean(axis=0), b - b.mean(axis=0))


def _pictures(playback: PlaybackIndex, duration: float, folder: Path) -> np.ndarray:
    """Sample the start, middle and end. Decode a short video in one pass."""
    length = duration if duration <= 6 else 2.0
    starts = [0.0] if duration <= 6 else [0.0, (duration - length) / 2, duration - length]
    # The last sample may fall on a frame boundary in just one file. Compare the
    # complete quarter seconds of their common duration, never a partial decode.
    count = int(length * 4)
    samples = []
    for start in starts:
        frames = playback.pictures(start, start + length, rate=4, width=32, workdir=folder)
        if len(frames) < count:
            raise ValueError("incomplete video samples")
        samples.append(frames[:count])
    return np.concatenate(samples).astype(np.float32)


def _alike(left: np.ndarray, right: np.ndarray) -> bool:
    """Correlation ignores the change in brightness and contrast when HDR becomes SDR."""
    x, y = left - left.mean(), right - right.mean()
    # A still shot with only rounding noise (less than one RGB level) proves nothing.
    left_power, right_power = float((x * x).mean()), float((y * y).mean())
    if min(left_power, right_power) < 1:
        return False
    # More than half the variation must be shared (squared correlation over one half).
    return float((x * y).mean()) > math.sqrt(0.5 * left_power * right_power)
