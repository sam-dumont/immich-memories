"""On an Intel GPU, the render worker is ready and accelerated whichever Intel path is asked for.

Opt-in like `tests/test_intel_gpu.py`: set TEST_INTEL_GPU=1 and run `make test-intel-gpu`
on a host with an Intel GPU (Tiger Lake / Gen12 or newer). Everywhere else it skips.
"""

from __future__ import annotations

import os

import pytest
from immich_memories_render_worker.native import NativeRenderer

pytestmark = [
    pytest.mark.intel_gpu,
    pytest.mark.skipif(
        os.environ.get("TEST_INTEL_GPU") != "1",
        reason="needs an Intel GPU: set TEST_INTEL_GPU=1 on a host that has one",
    ),
]


@pytest.fixture
def fresh_probe():
    from immich_memories.processing.hardware_detection import _cached_hardware_detection

    _cached_hardware_detection.forget(hits=True)
    yield
    _cached_hardware_detection.forget(hits=True)


@pytest.mark.parametrize("backend", ["auto", "qsv", "vaapi"])
def test_the_worker_is_ready_and_accelerated_on_each_intel_path(backend: str, fresh_probe):
    health = NativeRenderer(backend=backend).health()

    assert health["ready"], health
    # A pin this image can't open (QSV without its oneVPL runtime) falls back to the other
    # Intel path and says so; it never lands on the CPU while the chip encodes.
    assert health["backend"] in {"qsv", "vaapi"}, health
    if health["backend"] != backend and backend != "auto":
        assert backend in health["reason"], health
    assert health["encoders"], "no hardware encoder on this host"
    assert health["accelerated"], health
