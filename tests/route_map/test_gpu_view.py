"""A route map's ground is drawn by the kernel library where that runs, on a GPU or a processor,
and by NumPy otherwise, or from wherever the library fails: the film is made either way."""

from __future__ import annotations

import logging
import threading
import types

import numpy as np
import pytest

from immich_memories.route_map import gpu_view
from immich_memories.route_map.ink import ribbon
from immich_memories.route_map.view import Tilted
from immich_memories.titles.map_look import BLUE, ink_on
from tests.route_map.scenes import a_pose, a_ridge


class _Device:
    """Stands in for a map on a GPU, and notes which thread it is called on."""

    def __init__(self, *, starts: bool = True, frames: int = 1_000) -> None:
        self.starts, self.frames = starts, frames
        self.uploads = self.drawn = 0
        self.threads: set[int] = set()
        self.released = threading.Event()

    def upload(self, _terrain) -> _Device:
        self.uploads += 1
        if not self.starts:
            raise AssertionError("no memory left")
        return self

    def ground(self, scene) -> np.ndarray:
        self.threads.add(threading.get_ident())
        if self.drawn >= self.frames:
            raise RuntimeError("device lost")
        self.drawn += 1
        return np.full((scene.pose.height, scene.pose.width, 3), 7, np.uint8)

    def highest_before(self, _sight, turns, _away) -> np.ndarray:
        return np.full(len(turns), -5.0, np.float32)

    def ink(self, frame, layers) -> None:
        if self.drawn >= self.frames:
            raise RuntimeError("device lost")
        frame[:] = len(layers)

    def release(self) -> None:
        self.threads.add(threading.get_ident())
        self.released.set()


def _on(monkeypatch, device: _Device, backend: str = "CUDA") -> None:
    # WHY: the kernels and the runtime's start are the device boundary; CI has no GPU.
    monkeypatch.setattr(
        gpu_view, "_view_kernels", lambda: types.SimpleNamespace(GpuGround=device.upload)
    )
    monkeypatch.setattr("immich_memories.titles.kernels.init_kernels", lambda: backend)


def test_a_map_goes_up_once_and_every_frame_is_drawn_there(monkeypatch):
    device = _Device()
    _on(monkeypatch, device)
    terrain = a_ridge()

    frames = [Tilted(terrain, a_pose(distance=far)).ground() for far in (2_000.0, 1_900.0)]
    terrain.chip.close()

    assert all((frame == 7).all() for frame in frames)
    assert device.uploads == 1 and device.released.is_set()
    # CUDA works on the thread that started it and on no other.
    assert len(device.threads) == 1 and threading.get_ident() not in device.threads


@pytest.mark.parametrize("frames", [0, 1])
def test_a_gpu_that_fails_leaves_the_rest_to_the_processor(monkeypatch, caplog, frames):
    poses = [a_pose(distance=far) for far in (2_000.0, 1_900.0, 1_800.0)]
    alone = a_ridge()
    expected = [Tilted(alone, pose).ground() for pose in poses]
    device = _Device(frames=frames)
    _on(monkeypatch, device)
    terrain = a_ridge()

    with caplog.at_level(logging.WARNING):
        drawn = [Tilted(terrain, pose).ground() for pose in poses]

    assert device.drawn == frames and device.uploads == 1
    for frame, own in zip(drawn[frames:], expected[frames:], strict=True):
        np.testing.assert_array_equal(frame, own)
    assert device.released.wait(5)
    assert [record.message for record in caplog.records] == [
        "Route map goes on without the kernel library, it failed: RuntimeError: device lost"
    ]


@pytest.mark.parametrize(
    ("device", "backend"), [(_Device(starts=False), "CUDA"), (_Device(), None)]
)
def test_a_library_that_never_starts_is_asked_once(monkeypatch, device, backend):
    _on(monkeypatch, device, backend)
    terrain = a_ridge()

    for _ in range(3):
        assert not terrain.chip.draws
    assert Tilted(terrain, a_pose()).ground().any()
    assert device.uploads <= 1 and device.drawn == 0


@pytest.mark.parametrize(("memory", "drawn"), [(8_000_000_000, 1), (20_000_000, 0), (None, 0)])
def test_on_a_processor_the_library_draws_the_ground_where_it_fits(monkeypatch, memory, drawn):
    device = _Device()
    _on(monkeypatch, device, "CPU")
    size = memory and types.SimpleNamespace(size=memory)
    monkeypatch.setattr(gpu_view, "memory_budget", lambda: size)

    terrain = a_ridge()
    frame = Tilted(terrain, a_pose()).ground()

    assert device.drawn == drawn and (frame == 7).all() == bool(drawn)
    # Strokes are as quick with OpenCV there.
    assert not terrain.chip.ink(frame, [])


@pytest.mark.parametrize(("failure", "asked"), [(None, True), ("crashed on this CPU", False)])
def test_the_kernels_are_only_loaded_where_the_probe_saw_one_run(monkeypatch, failure, asked):
    from immich_memories.titles import gpu_work, kernel_backend_probe

    monkeypatch.setattr(kernel_backend_probe, "kernel_dispatch_failure", lambda: failure)
    gpu_work.kernels_run_here.cache_clear()
    try:
        assert gpu_work.kernels_run_here() is asked
    finally:
        gpu_work.kernels_run_here.cache_clear()


@pytest.mark.parametrize(
    ("gpu", "kernels", "memory", "quickly"),
    [
        (True, True, 1_000_000_000, True),
        (False, True, 4_000_000_000, True),
        (False, True, 2_000_000_000, False),
        (False, False, 64_000_000_000, False),
    ],
)
def test_a_map_is_drawn_quickly_where_the_kernels_are(monkeypatch, gpu, kernels, memory, quickly):
    monkeypatch.setattr(gpu_view, "kernels_run_on_a_gpu", lambda: gpu)
    monkeypatch.setattr(gpu_view, "kernels_run_here", lambda: kernels)
    monkeypatch.setattr(gpu_view, "memory_budget", lambda: types.SimpleNamespace(size=memory))

    assert gpu_view.draws_quickly() is quickly


def test_a_map_that_is_dropped_lets_go_of_the_gpu(monkeypatch):
    device = _Device()
    _on(monkeypatch, device)
    terrain = a_ridge()
    assert terrain.chip.draws

    del terrain

    assert device.released.wait(5)
    assert threading.get_ident() not in device.threads


def _line_onto(chip) -> np.ndarray:
    frame = np.full((120, 160, 3), 225, np.uint8)
    points = np.stack([np.linspace(10, 150, 40), np.linspace(20, 100, 40)], axis=1)
    ink = ink_on(frame[::10, ::10].reshape(-1, 3), BLUE)
    seen = np.arange(40) > 9
    ribbon(frame, points, np.full(40, 6.0), seen, 1.0, ink, chip=chip)
    return frame


def test_the_line_goes_to_the_gpu_in_one_go(monkeypatch):
    _on(monkeypatch, _Device())
    terrain = a_ridge()

    # What is behind a hill, the shadow, the rim and the line.
    assert (_line_onto(terrain.chip) == 4).all()


def test_a_line_the_gpu_fails_on_is_drawn_whole_by_the_processor(monkeypatch):
    _on(monkeypatch, _Device(frames=0))
    terrain = a_ridge()

    np.testing.assert_array_equal(_line_onto(terrain.chip), _line_onto(None))
