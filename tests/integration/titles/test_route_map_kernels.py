"""The kernels draw a route map's ground as NumPy does, on the GPU and on the processor.

What needs a GPU (CUDA, Metal, Vulkan) skips where the kernel library doesn't start on one.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.route_map import gpu_view
from immich_memories.route_map.close_up import BLOCK, Blocks, CloseUp
from immich_memories.route_map.ink import ribbon
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.sight import ACROSS
from immich_memories.route_map.terrain import Terrain, Tone, style_for
from immich_memories.route_map.view import Tilted
from immich_memories.titles.gpu_work import kernels_run_here, kernels_run_on_a_gpu
from immich_memories.titles.kernels import release_kernels
from immich_memories.titles.map_look import BLUE, ink_on
from tests.route_map.scenes import a_pose, a_ridge

pytestmark = pytest.mark.integration

# Captured before the suite pins the ground to NumPy for every test.
REAL_KERNELS = gpu_view._view_kernels


@pytest.fixture
def on_a_gpu(monkeypatch):
    if not kernels_run_on_a_gpu():
        pytest.skip("the kernel library does not run on a GPU here")
    # WHY: the switch under comparison.
    monkeypatch.setattr(gpu_view, "_view_kernels", REAL_KERNELS)


@pytest.fixture
def on_the_processor(monkeypatch):
    if not kernels_run_here():
        pytest.skip("the kernel library does not run here")
    monkeypatch.setattr(gpu_view, "_view_kernels", REAL_KERNELS)
    # WHY: a machine with a GPU stands in for one without. The library keeps where it started.
    monkeypatch.setenv("IMMICH_FORCE_CPU", "1")
    release_kernels()
    yield
    release_kernels()


def _fields(chance: np.random.Generator, rows: int, columns: int) -> np.ndarray:
    coarse = (chance.random((rows // 4, columns // 4, 3)) * 255).astype(np.uint8)
    return np.asarray(cv2.resize(coarse, (columns, rows), interpolation=cv2.INTER_LINEAR))


def _country() -> Terrain:
    """Hills of all sizes, fields, and blocks around the middle that are two to eight times as
    fine."""
    chance = np.random.default_rng(7)
    grid = Grid(-6_400.0, -6_400.0, 20.0, 640, 640)
    heights = sum(
        size * cv2.resize(chance.random((cells, cells)), (640, 640), interpolation=cv2.INTER_CUBIC)
        for cells, size in ((5, 500), (20, 160), (80, 25))
    ).astype(np.float32)
    down, across = np.indices((640 // BLOCK, 640 // BLOCK))
    aside = np.hypot(down - 9.5, across - 9.5)
    blocks = Blocks(grid, np.clip(np.ceil((8 - aside) / 2), 0, 3).astype(np.uint8))
    close = CloseUp(blocks)
    for part in blocks.parts():
        own = blocks.grid_of(part)
        close.keep(part, _fields(chance, own.rows, own.columns))
    style = style_for(Tone(0.0, 700.0), BLUE)
    return Terrain(grid, heights, _fields(chance, 640, 640), style, close)


@pytest.mark.parametrize("kernels", ["on_a_gpu", "on_the_processor"])
@pytest.mark.parametrize(
    "looks",
    [
        {"distance": 900.0, "pitch": 14.0},
        {"distance": 2_500.0, "pitch": 30.0, "heading": 130.0},
        {"distance": 9_000.0, "pitch": 45.0, "heading": 300.0},
        {"distance": 700.0, "pitch": 4.0, "heading": 215.0},
    ],
    ids=["close", "hills", "the whole map", "the horizon"],
)
def test_the_ground_and_what_hides_it_are_the_same(request, kernels, looks):
    request.getfixturevalue(kernels)
    terrain = _country()
    pose = a_pose(z=600.0, focal=1_100.0, across=480.0, down=300.0, width=960, height=540, **looks)
    view = Tilted(terrain, pose)
    x, y = np.linspace(-3_000, 3_000, 200), np.linspace(2_500, -4_000, 200)
    z = terrain.height_at(x, y) + 8

    drawn, clear = view.ground(), view.clear(x, y, z)
    assert terrain.chip.draws
    again = view.ground()
    terrain.chip.close()
    # WHY: NumPy's own frame, to compare with.
    terrain.chip.ground = terrain.chip.highest_before = lambda *_: None

    # With as many columns as the kernels have; by itself NumPy draws half of them.
    difference = np.abs(drawn.astype(int) - view._on_the_processor(ACROSS))
    assert difference.mean() < 0.7
    # Rounding shows most at a hill's edge, in a pixel here and there.
    assert np.percentile(difference, 99.9) <= 4 and (difference > 8).mean() < 1e-4
    np.testing.assert_array_equal(drawn, again)
    assert np.abs(drawn.astype(int) - view.ground()).mean() < 2.5
    own = view.clear(x, y, z)
    assert (np.sign(own) == np.sign(clear))[np.abs(own) > 0.01].all()


@pytest.mark.parametrize("unit", [0.5, 1.0, 2.0])
def test_the_line_and_its_shadow_look_the_same(on_a_gpu, unit):
    """In and out of the frame, with hairpins, and in part behind a hill."""
    ground = _fields(np.random.default_rng(3), 1080, 1920) // 5 + 190
    at = np.linspace(0, 1, 1_200)
    points = np.stack([960 + 1_100 * np.sin(at * 19), 540 + 500 * np.cos(at * 7)], axis=1)
    wide = np.linspace(5, 12, 1_200) * unit
    seen = np.sin(at * 40) > -0.7
    ink = ink_on(ground[::20, ::20].reshape(-1, 3), BLUE)
    terrain = a_ridge()
    here, there = ground.copy(), ground.copy()

    ribbon(here, points, wide, seen, unit, ink)
    ribbon(there, points, wide, seen, unit, ink, chip=terrain.chip)
    assert terrain.chip.draws
    terrain.chip.close()

    drawn = (here != ground).any(axis=2)
    difference = np.abs(here.astype(int) - there)
    assert difference[drawn].mean() < 4
    assert difference[~drawn].max() <= 3
    # As broad: neither more nor less ink in all.
    assert abs((here[drawn].astype(int) - there[drawn]).mean()) < 1
