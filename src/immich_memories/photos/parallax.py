"""An eased move past a still's middle distance, in the film's own RGB values."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from operator import methodcaller
from typing import TYPE_CHECKING

import cv2
import numpy as np

from immich_memories.photos.renderer import eased
from immich_memories.titles.gpu_work import OnTheGpu, kernels_run_on_a_gpu

if TYPE_CHECKING:
    from immich_memories.api.models import Asset
    from immich_memories.photos.parallax_kernels import GpuParallax

logger = logging.getLogger(__name__)


def may_have_depth(asset: Asset) -> bool:
    """Only an unedited photo still lines up with its HEIC depth image."""
    return (
        not asset.is_video
        and not asset.is_edited
        and asset.original_file_name.lower().endswith(".heic")
    )


def _device(pixels: np.ndarray) -> OnTheGpu[GpuParallax] | None:
    try:
        if not kernels_run_on_a_gpu():
            return None
        from immich_memories.photos.parallax_kernels import GpuParallax

        return OnTheGpu.put(lambda: GpuParallax(pixels), "Parallax is drawn")
    except Exception:  # WHY: a failed device still leaves OpenCV the whole picture.
        logger.warning("The GPU could not take the photo. Drawing parallax on the CPU.")
        return None


class Parallax:
    """One photo, the view at rest and how far each pixel moves to either side."""

    def __init__(self, pixels: np.ndarray, depth: np.ndarray, seed: int) -> None:
        self._pixels = pixels
        height, width = pixels.shape[:2]
        centre = np.array([(width - 1) / 2, (height - 1) / 2], dtype=np.float32)
        grid = np.empty((height, width, 2), dtype=np.float32)
        grid[:, :, 0] = np.arange(width)
        grid[:, :, 1] = np.arange(height)[:, None]
        grid -= centre
        self._view = grid / 1.04 + centre

        smooth = cv2.GaussianBlur(cv2.resize(depth, (width, height)), (0, 0), 0.01 * width)
        relief = cv2.remap(smooth, self._view, None, cv2.INTER_LINEAR) - np.median(smooth)
        # One seed in five pushes towards the centre. The others traverse the picture.
        direction = seed % 5
        if direction == 4:
            grid /= centre
        else:
            grid[:] = ((1, 0), (-1, 0), (0, 1), (0, -1))[direction]
        travel = 0.012 * width
        grid *= (travel * relief)[:, :, None]
        # In a very wide photo the top margin can be narrower than the vertical
        # move. Ease it down over the last few rows instead of repeating an edge.
        y = self._view[:, 0, 1]
        room = np.minimum(y, height - 1 - y)
        grid[:, :, 1] *= np.minimum(1, (room + y[0]) / (2 * travel))[:, None]
        self._travel = grid

    def maps(self, at: float) -> tuple[np.ndarray, np.ndarray]:
        """Source pixels and the 1/32-pixel weights OpenCV and the kernel share."""
        phase = 1 - 2 * eased("ease-in-out", at)
        where = cv2.scaleAdd(self._travel, phase, self._view)
        # A two-channel map already contains both axes. OpenCV's stubs still require y.
        return cv2.convertMaps(where, None, cv2.CV_16SC2)  # type: ignore[call-overload]

    def frames(self, count: int, *, hardware: bool) -> Iterator[np.ndarray]:
        """Draw each frame once. If a device fails, OpenCV draws that frame and the rest."""
        device = _device(self._pixels) if hardware else None
        try:
            for n in range(count):
                maps = self.maps(n / max(1, count - 1))
                if device is not None:
                    try:
                        frame = device.call(methodcaller("cut", *maps))
                    except RuntimeError:
                        logger.warning("Drawing the rest of the parallax move on the CPU.")
                        device.close()
                        device = None
                    else:
                        yield frame
                        continue
                yield cv2.remap(self._pixels, *maps, cv2.INTER_LINEAR)
        finally:
            if device is not None:
                device.close()
