"""An HDR film's title frame in ordinary video's values and back, on the device.

What a title does to the picture behind its words is made for ordinary video. This is
`picture_mix`'s way there and back, with its tables, for a frame that stays on the device.

Kept without `from __future__ import annotations`: the kernel library reads its parameter
annotations at compile time. They are calls, which mypy takes for no type.
"""

from collections.abc import Callable
from functools import cache

import numpy as np

from .gpu_kernel_backend import ti


class OrdinaryLight:
    """One kind of HDR film, "pq" or "hlg"."""

    def __init__(self, transfer: str) -> None:
        # WHY here: OpenCV is not loaded for the fonts, which import this package.
        from immich_memories.processing.picture_mix import film_curves

        to_light, to_values, self._root = film_curves(transfer)
        self._there, self._back = _kernels()
        self._bend = 0.2 if transfer == "hlg" else 0.0
        self._to_light, self._to_values = _table(to_light), _table(to_values)

    def there(self, frame, rest) -> None:
        """The frame from 0 to 1 as ordinary video has it. `rest` gets what is lighter than white
        or stronger than its colours."""
        self._there(frame, rest, self._to_light, self._bend)

    def back(self, frame, rest) -> None:
        self._back(frame, rest, self._to_values, self._root, 1 / (1 + self._bend) - 1)


def _table(values: np.ndarray):
    table = ti.ndarray(dtype=ti.f32, shape=values.shape)
    table.from_numpy(values)
    return table


@cache
def _kernels() -> tuple[Callable[..., None], Callable[..., None]]:
    helpers = _helpers()
    return _compile_there(*helpers), _compile_back(*helpers)


def _helpers() -> tuple[Callable, Callable, Callable]:
    from immich_memories.processing.picture_mix import LUMA_2020

    red, blue = LUMA_2020

    @ti.func
    def looked_up(table: ti.template(), share: ti.f32) -> ti.f32:  # type: ignore[valid-type]
        last = table.shape[0] - 1
        at = ti.max(0.0, ti.min(1.0, share)) * last
        low = ti.min(ti.cast(at, ti.i32), last - 1)
        return table[low] + (table[low + 1] - table[low]) * (at - low)

    @ti.func
    def turned(light, m):
        return ti.Vector(
            [m[n][0] * light[0] + m[n][1] * light[1] + m[n][2] * light[2] for n in range(3)]
        )

    @ti.func
    def bent(light, power: ti.f32):
        whole = red * light[0] + (1.0 - red - blue) * light[1] + blue * light[2]
        return light * ti.pow(ti.max(whole, 1e-9), power)

    return looked_up, turned, bent


def _compile_there(looked_up: Callable, turned: Callable, bent: Callable) -> Callable[..., None]:
    from immich_memories.processing.picture_mix import NARROW

    narrow = NARROW.tolist()

    @ti.kernel
    def there(
        frame: ti.types.ndarray(dtype=ti.f32, ndim=3),  # type: ignore[valid-type]
        rest: ti.types.ndarray(dtype=ti.f32, ndim=3),  # type: ignore[valid-type]
        to_light: ti.types.ndarray(dtype=ti.f32, ndim=1),  # type: ignore[valid-type]
        bend: ti.f32,
    ):
        for y, x in ti.ndrange(frame.shape[0], frame.shape[1]):
            light = ti.Vector([0.0, 0.0, 0.0])
            for c in ti.static(range(3)):
                light[c] = looked_up(to_light, frame[y, x, c])
            light = turned(bent(light, bend), narrow)
            for c in ti.static(range(3)):
                value = ti.pow(ti.abs(light[c]), 1.0 / 2.4)
                value = -value if light[c] < 0.0 else value
                frame[y, x, c] = ti.max(0.0, ti.min(1.0, value))
                rest[y, x, c] = value - frame[y, x, c]

    return there


def _compile_back(looked_up: Callable, turned: Callable, bent: Callable) -> Callable[..., None]:
    from immich_memories.processing.picture_mix import WIDE

    wide = WIDE.tolist()

    @ti.kernel
    def back(
        frame: ti.types.ndarray(dtype=ti.f32, ndim=3),  # type: ignore[valid-type]
        rest: ti.types.ndarray(dtype=ti.f32, ndim=3),  # type: ignore[valid-type]
        to_values: ti.types.ndarray(dtype=ti.f32, ndim=1),  # type: ignore[valid-type]
        root: ti.f32,
        bend: ti.f32,
    ):
        for y, x in ti.ndrange(frame.shape[0], frame.shape[1]):
            light = ti.Vector([0.0, 0.0, 0.0])
            for c in ti.static(range(3)):
                value = frame[y, x, c] + rest[y, x, c]
                light[c] = ti.pow(ti.abs(value), 2.4)
                light[c] = -light[c] if value < 0.0 else light[c]
            light = turned(light, wide)
            for c in ti.static(range(3)):
                light[c] = ti.max(light[c], 0.0)
            # WHY a name of its own: given back to `light`, the compiler leaves the bend out.
            scene = bent(light, bend)
            for c in ti.static(range(3)):
                frame[y, x, c] = looked_up(to_values, ti.pow(scene[c], 0.25) * root)

    return back
