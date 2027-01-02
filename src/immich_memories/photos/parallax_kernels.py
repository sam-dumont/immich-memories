"""Sample a photo on the kernel thread using OpenCV's fixed point maps.

Quadrants reads the types at import time. Import only after the backend probe.
"""

import numpy as np

from immich_memories.titles.gpu_kernel_backend import ti


@ti.kernel
def _sample(
    photo: ti.types.ndarray(ndim=3),  # type: ignore[valid-type]
    frame: ti.types.ndarray(ndim=3),  # type: ignore[valid-type]
    origin: ti.types.ndarray(dtype=ti.i16, ndim=3),  # type: ignore[valid-type]
    fraction: ti.types.ndarray(dtype=ti.u16, ndim=2),  # type: ignore[valid-type]
):
    for y, x in ti.ndrange(frame.shape[0], frame.shape[1]):
        left = ti.cast(origin[y, x, 0], ti.i32)
        top = ti.cast(origin[y, x, 1], ti.i32)
        right = ti.min(left + 1, photo.shape[1] - 1)
        bottom = ti.min(top + 1, photo.shape[0] - 1)
        # cv2.convertMaps packs the two five-bit fractions in this order.
        pair = ti.cast(fraction[y, x], ti.i32)
        fx, fy = pair & 31, pair >> 5
        for c in ti.static(range(3)):
            upper = photo[top, left, c] * (32 - fx) + photo[top, right, c] * fx
            lower = photo[bottom, left, c] * (32 - fx) + photo[bottom, right, c] * fx
            frame[y, x, c] = (upper * (32 - fy) + lower * fy + 512) >> 10


class GpuParallax:
    """Hold the photo and one output frame for the length of the move."""

    def __init__(self, photo: np.ndarray) -> None:
        dtype = ti.u8 if photo.dtype == np.uint8 else ti.u16
        self._photo = ti.ndarray(dtype, shape=photo.shape)
        self._photo.from_numpy(np.ascontiguousarray(photo))
        self._frame = ti.ndarray(dtype, shape=photo.shape)

    def cut(self, origin: np.ndarray, fraction: np.ndarray) -> np.ndarray:
        """One frame in the photo's original bit depth."""
        _sample(self._photo, self._frame, origin, fraction)
        return self._frame.to_numpy()

    def release(self) -> None:
        """Release both device buffers on their owner thread."""
        self._photo = self._frame = None
