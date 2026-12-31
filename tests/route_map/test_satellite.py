"""How the finer satellite picture gets into the ground of a route map."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.route_map.satellite import Structure


def _ground(cell: float, metres: float) -> np.ndarray:
    """Fields and woods of some fifty metres, each with a grain of a few: how bright they are."""
    chance = np.random.default_rng(3)
    side = round(metres / cell)
    rough = cv2.GaussianBlur(chance.normal(size=(side, side)).astype(np.float32), (0, 0), 30 / cell)
    grain = cv2.GaussianBlur(chance.normal(size=(side, side)).astype(np.float32), (0, 0), 3 / cell)
    return np.clip(110 + 30 * rough / rough.std() + 12 * grain / grain.std(), 20, 235)


@pytest.mark.parametrize(("cell", "scale", "least"), [(1.0, 1, 0.8), (1.5, 1, 0.8), (3.0, 2, 0.55)])
def test_the_fine_picture_shows_up_to_where_it_ends(cell, scale, least):
    """The fine picture covers what the camera sees and no more. Its end says nothing of whether
    the two pictures show the same, from close by or from further off."""
    metres = 1500 * scale
    bright = _ground(cell, metres)
    composite = cv2.GaussianBlur(bright, (0, 0), 10 / cell)
    composite = np.repeat(composite[..., None], 3, axis=2).astype(np.uint8)
    heights = np.zeros(bright.shape, np.float32)
    all_of_it = bright.astype(np.uint8)
    ends = np.zeros_like(all_of_it)
    inside = slice(round(400 * scale / cell), round(1100 * scale / cell))
    ends[inside, inside] = all_of_it[inside, inside]

    def grain(fine):
        shown = Structure(composite, fine, heights, cell)
        light = shown.light + shown.near.astype(np.float32)
        middle = slice(round(600 * scale / cell), round(900 * scale / cell))
        return np.std((light - cv2.GaussianBlur(light, (0, 0), 8 / cell))[middle, middle])

    assert grain(None) < 0.4 * grain(all_of_it)
    assert grain(ends) > least * grain(all_of_it)
