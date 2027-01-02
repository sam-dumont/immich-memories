"""Whether a photo move's frames are cut on the GPU, and the cutter that does it.

A move warps the resampled picture, warps and enlarges its blurred fill and
places the one in the other, every frame: 61 to 136 ms of CPU a 4K frame on the
render worker, 19 to 25 ms on an M-series Mac. The title kernel library runs the
same warps on CUDA or Metal for the cost of bringing the frame back (#2760).

Nothing here loads that library until its probe has said it can run: a
processor without AVX dies inside the load (#910). A machine whose kernels only
run on the CPU keeps OpenCV, which is quicker there.

Stills are prepared on several threads, and on CUDA the library only works from
the thread that started it (`titles.gpu_work`). Before that, each still on the worker
failed to allocate with CUDA_ERROR_INVALID_CONTEXT and was cut on the CPU (#2785).
"""

from __future__ import annotations

import logging
from types import ModuleType
from typing import TYPE_CHECKING, Protocol

import numpy as np

from immich_memories.titles.gpu_work import OnTheGpu, kernels_run_on_a_gpu

if TYPE_CHECKING:
    from immich_memories.photos.renderer import FrameView, KenBurnsLayers

logger = logging.getLogger(__name__)

_DEPTHS = (np.dtype(np.uint8), np.dtype(np.uint16))


class FrameCutter(Protocol):
    def cut(self, view: FrameView) -> np.ndarray: ...

    def close(self) -> None: ...


class _DeviceCutter(Protocol):
    def cut(self, view: FrameView) -> np.ndarray: ...

    def release(self) -> None: ...


def _move_kernels() -> ModuleType | None:
    """The move kernels, once the probe has seen the kernel library run on a GPU here."""
    if not kernels_run_on_a_gpu():
        return None
    from immich_memories.photos import move_kernels

    return move_kernels


class KernelThreadCutter:
    """A still on the device, cut from whichever thread prepares it."""

    def __init__(self, still: OnTheGpu[_DeviceCutter]) -> None:
        self._still = still

    def cut(self, view: FrameView) -> np.ndarray:
        return self._still.call(lambda device: device.cut(view))

    def close(self) -> None:
        self._still.close()


def gpu_cutter(layers: KenBurnsLayers) -> FrameCutter | None:
    """A GPU cutter for this still's frames, or None to cut them with OpenCV."""
    big = layers.big
    if big.dtype not in _DEPTHS or big.ndim != 3 or big.shape[2] != 3:
        return None
    try:
        kernels = _move_kernels()
        if kernels is None:
            return None
        still = OnTheGpu.put(lambda: kernels.GpuFrameCutter(layers), "Photo moves are cut")
    except Exception as exc:  # noqa: BLE001 — any device failure leaves the still to OpenCV
        logger.warning("Photo move on the CPU, the GPU could not take the still: %s", exc)
        return None
    return None if still is None else KernelThreadCutter(still)
