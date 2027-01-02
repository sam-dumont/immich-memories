"""Work a part of the app does with kernels: put there once, called many times, let go of.

What every user of the kernel library has to get right is here. The library is only loaded where
its own probe has seen a kernel run: a processor without AVX2 dies at the first one (#910). On CUDA
it only works from the thread that started it, so every call goes to the kernel thread
(`titles.kernel_thread`), and memory freed on any other thread aborts the process (#2785).

Who asks says whether the processor will do for its kernels when there is no GPU, and what happens
where they don't run at all.
"""

from __future__ import annotations

import functools
import logging
import platform
from collections.abc import Callable
from typing import Generic, Protocol, TypeVar

from immich_memories.titles.kernel_thread import on_kernel_thread, release_on_kernel_thread

__all__ = ["OnTheGpu", "kernels_run_here", "kernels_run_on_a_gpu"]

logger = logging.getLogger(__name__)

_GPU_BACKENDS = frozenset({"Metal", "CUDA", "Vulkan"})


class _Kept(Protocol):
    def release(self) -> None: ...


_Work = TypeVar("_Work", bound=_Kept)
_Answer = TypeVar("_Answer")


@functools.cache
def kernels_run_here() -> bool:
    """Whether the probe has seen a kernel run, if only on the processor. Only then may a module
    of kernels be imported."""
    from immich_memories.titles.kernel_backend_probe import kernel_dispatch_failure

    return kernel_dispatch_failure() is None


@functools.cache
def kernels_run_on_a_gpu() -> bool:
    """Whether the probe has seen the kernel library run on a GPU here."""
    from immich_memories.titles.kernel_backend_probe import gpu_backend

    return kernels_run_here() and gpu_backend(platform.system())[0] is not None


@functools.cache
def _note(what: str, backend: str) -> None:
    logger.info("%s with kernels (%s)", what, backend)


class OnTheGpu(Generic[_Work]):
    """Something with buffers on the device, used from any thread."""

    def __init__(self, work: _Work, backend: str) -> None:
        self._work: _Work | None = work
        self.on_gpu = backend in _GPU_BACKENDS

    @classmethod
    def put(
        cls, make: Callable[[], _Work], what: str, *, or_processor: bool = False
    ) -> OnTheGpu[_Work] | None:
        """Start the library if it isn't running, and make the work there; None without a GPU,
        unless its kernels are worth running on the processor too.

        Started here rather than once: an idle worker resets the library between jobs
        (`release_kernels`), and the next job starts it again.
        """
        started = on_kernel_thread(_plainly, functools.partial(_started, make, what, or_processor))
        return None if started is None else cls(*started)

    def call(self, use: Callable[[_Work], _Answer]) -> _Answer:
        """What `use` gives for the work, or its failure as a RuntimeError."""
        work = self._work
        if work is None:
            raise RuntimeError("its device buffers were released")
        return on_kernel_thread(_plainly, functools.partial(use, work))

    def close(self) -> None:
        """Free the device's memory, and wait for it."""
        work, self._work = self._work, None
        if work is not None:
            on_kernel_thread(work.release)

    def __del__(self) -> None:
        # Dropped unclosed, the buffers must not be freed on this thread.
        work, self._work = self._work, None
        if work is not None:
            release_on_kernel_thread(work.release)


def _started(make: Callable[[], _Work], what: str, or_processor: bool) -> tuple[_Work, str] | None:
    from immich_memories.titles.kernels import init_kernels

    backend = init_kernels()
    if backend is None or not (or_processor or backend in _GPU_BACKENDS):
        return None
    work = make()
    _note(what, backend)
    return work, backend


def _plainly(call: Callable[[], _Answer]) -> _Answer:
    """On the kernel thread: a failure without its traceback. That holds device buffers, and the
    thread that drops it would free them."""
    try:
        return call()
    except Exception as exc:  # noqa: BLE001 — raised again below
        failure = f"{type(exc).__name__}: {exc}"
    raise RuntimeError(failure)
