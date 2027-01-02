"""Whether a route map's tilted ground is drawn with kernels, and the map's hold on them.

They run on the GPU, or on every core of a processor without one. Where the library doesn't run,
and from wherever it fails, at the first frame or halfway through a map, `view` draws the same
ground with NumPy.
"""

from __future__ import annotations

import logging
import threading
import weakref
from collections.abc import Callable, Sequence
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple, Protocol, TypeVar

import numpy as np

from immich_memories.processing.memory_budget import memory_budget
from immich_memories.route_map.side_by_side import has_room
from immich_memories.titles.gpu_work import OnTheGpu, kernels_run_here, kernels_run_on_a_gpu

if TYPE_CHECKING:
    from immich_memories.route_map.ink import Layer, Pixels
    from immich_memories.route_map.sight import Sight
    from immich_memories.route_map.terrain import Terrain
    from immich_memories.route_map.view import Air, Pose
    from immich_memories.tracks.line import Floats

__all__ = ["Chip", "Scene", "draws_quickly"]

logger = logging.getLogger(__name__)

_Answer = TypeVar("_Answer")


class Scene(NamedTuple):
    """All that a frame's ground depends on, besides the ground itself."""

    sight: Sight
    pose: Pose
    air: Air
    haze: tuple[int, int, int]
    sky: tuple[int, int, int]


class _Device(Protocol):
    def ground(self, scene: Scene) -> Pixels: ...

    def highest_before(self, sight: Sight, turns: Floats, before: Floats) -> np.ndarray: ...

    def ink(self, frame: Pixels, layers: Sequence[Layer]) -> None: ...

    def release(self) -> None: ...


# The kernels hold a pixel of the ground in four bytes, and as much again for what is worked out.
_BYTES_OF_GROUND = 2


# What a full HD map takes of it, its heights included.
_BYTES_OF_A_MAP = 310_000_000


def draws_quickly() -> bool:
    """Whether maps are drawn with kernels here. With NumPy, a camera that moves all the time adds
    minutes to a film on a small machine."""
    return kernels_run_on_a_gpu() or (kernels_run_here() and _fits(_BYTES_OF_A_MAP))


def _fits(size: int) -> bool:
    """Whether the kernels' own copy of a map fits next to it: on a processor both are in the same
    memory, and a small container needs that for the rest of the film."""
    memory = memory_budget()
    return memory is not None and has_room(memory.size, size)


def _size_of(terrain: Terrain) -> int:
    close = terrain.close.sheets if terrain.close is not None else ()
    ground = sum(picture.nbytes for picture in (*terrain.copies, *(s.picture for s in close)))
    return terrain.heights.nbytes + _BYTES_OF_GROUND * ground


def _view_kernels() -> ModuleType | None:
    """The view's kernels, once the probe has seen the kernel library run here."""
    if not kernels_run_here():
        return None
    from immich_memories.route_map import view_kernels

    return view_kernels


class Chip:
    """A map on the device, from its first frame until it is closed. It answers None wherever the
    kernels don't run."""

    def __init__(self, terrain: Terrain) -> None:
        # The terrain holds this: held back, neither would go when a map is done.
        self._terrain = weakref.ref(terrain)
        self._map: OnTheGpu[_Device] | None = None
        self._asked = False
        self._lock = threading.Lock()

    @property
    def draws(self) -> bool:
        """Whether frames are drawn on the device; asked first, this uploads the map."""
        return self._there() is not None

    def ground(self, scene: Scene) -> Pixels | None:
        return self._try(lambda device: device.ground(scene))

    def highest_before(self, sight: Sight, turns: Floats, before: Floats) -> np.ndarray | None:
        return self._try(lambda device: device.highest_before(sight, turns, before))

    def ink(self, frame: Pixels, layers: Sequence[Layer]) -> bool:
        """Lay the pieces of a line onto a frame; whether that was done. Without a GPU it isn't:
        OpenCV's strokes are as quick on a processor, and several frames can have theirs at once."""
        there = self._there()
        if there is None or not there.on_gpu:
            return False

        def laid(device: _Device) -> bool:
            device.ink(frame, layers)
            return True

        return self._try(laid) is not None

    def close(self) -> None:
        """Free the device's memory, and wait for it. The next frame would upload the map again."""
        with self._lock:
            gone, self._map, self._asked = self._map, None, False
        if gone is not None:
            gone.close()

    def _there(self) -> OnTheGpu[_Device] | None:
        with self._lock:
            terrain = self._terrain()
            if not self._asked and terrain is not None:
                self._asked = True
                try:
                    kernels = _view_kernels()
                    if kernels is not None:
                        self._map = OnTheGpu.put(
                            lambda: kernels.GpuGround(terrain),
                            "Route maps are drawn",
                            or_processor=_fits(_size_of(terrain)),
                        )
                except Exception as exc:  # noqa: BLE001 — any device failure leaves it to NumPy
                    logger.warning(
                        "Route map without the kernel library, it could not take it: %s", exc
                    )
            return self._map

    def _try(self, use: Callable[[_Device], _Answer]) -> _Answer | None:
        there = self._there()
        if there is None:
            return None
        try:
            return there.call(use)
        except Exception as exc:  # noqa: BLE001 — NumPy draws what the device can't
            self._give_up(there, exc)
            return None

    def _give_up(self, failed: OnTheGpu[_Device], why: Exception) -> None:
        with self._lock:
            # Frames are drawn side by side: the first to fail says it and lets go.
            if self._map is not failed:
                return
            self._map = None
        logger.warning("Route map goes on without the kernel library, it failed: %s", why)
        failed.close()
