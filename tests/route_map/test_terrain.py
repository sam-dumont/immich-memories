"""Painting a country a band at a time gives the picture that painting it whole does."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.route_map import side_by_side, terrain
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.terrain import PLAINS, Surface, Terrain, Tone, style_for
from immich_memories.titles.map_look import BLUE

GRID = Grid(0.0, 0.0, 13.0, 300, 700)


def surface() -> Surface:
    """Hills, a wood, fields, a town and a lake, all at random."""
    chance = np.random.default_rng(5)
    rough = chance.random((GRID.rows, GRID.columns)).astype(np.float32)
    hills = cv2.normalize(cv2.GaussianBlur(rough, (0, 0), 18), None, 100, 1_500, cv2.NORM_MINMAX)
    blocks = chance.choice([0, 10, 40, 50, 80], (GRID.rows // 20, GRID.columns // 20))
    land = np.kron(blocks, np.ones((20, 20), int)).astype(np.uint8)
    return Surface(hills, land, chance.integers(1, 256, (*land.shape, 3)).astype(np.uint8))


def test_flat_fields_keep_the_quiet_colour_that_was_chosen_for_them():
    flat = np.full((GRID.rows, GRID.columns), 40, np.float32)
    crops = Surface(flat, np.full(flat.shape, 40, np.uint8), np.zeros((*flat.shape, 3), np.uint8))

    picture = Terrain.painted(GRID, crops, PLAINS, Tone.of(flat)).copies[0]

    assert picture[350, 150] == pytest.approx((214, 202, 176), abs=2)


@pytest.mark.parametrize("style", [style_for(Tone(0.0, 2_000.0), BLUE), PLAINS])
def test_bands_leave_no_seam(style, monkeypatch):
    tone = Tone.of(surface().heights)

    def painted(cells):
        monkeypatch.setattr(terrain, "_BAND_CELLS", cells)
        return Terrain.painted(GRID, surface(), style, tone)

    whole, banded = painted(10**9), painted(1)

    assert (whole.heights == banded.heights).all()
    apart = np.abs(whole.copies[0].astype(int) - banded.copies[0])
    assert apart.max() <= 1
    # Rounding alone, never a row of its own.
    assert (apart.max(axis=2).mean(axis=1) < 0.05).all()
    assert np.ptp(whole.copies[0]) > 60


def test_parallel_and_serial_bands_produce_identical_ground(monkeypatch):
    # WHY: use the same band boundaries and force both scheduling paths on every machine.
    monkeypatch.setattr(terrain, "_BAND_CELLS", GRID.columns * 64)
    tone = Tone.of(surface().heights)
    style = style_for(tone, BLUE)

    def painted(workers):
        monkeypatch.setattr(side_by_side, "at_once", lambda *_: workers)
        return Terrain.painted(GRID, surface(), style, tone)

    serial, parallel = painted(1), painted(4)
    np.testing.assert_array_equal(serial.heights, parallel.heights)
    for before, after in zip(serial.copies, parallel.copies, strict=True):
        np.testing.assert_array_equal(before, after)
