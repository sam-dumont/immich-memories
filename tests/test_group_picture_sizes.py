"""A group never blows a small picture up: past twice its own size it goes, and the log says so."""

import logging
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.generate_dynamic import SourceMissing
from immich_memories.generate_groups import _check_sizes
from immich_memories.processing.group_scene import ScenePicture, full_screen, placed

SCREEN = (1080, 1920)


def _on_the_whole_screen(width: int, height: int):
    """Two pictures of this size, each filling an upright screen, and their places."""
    shape = ScenePicture(width / height, key="p")
    places = placed([full_screen(n, "p", shape, SCREEN).whole for n in range(2)])
    pixels = np.zeros((height, width, 3), np.float32)
    still = SimpleNamespace(pixels=pixels)
    return places, [SimpleNamespace(asset_id=f"p{n}", still=still) for n in range(2)]


def test_a_small_picture_does_not_fill_the_screen(caplog):
    with caplog.at_level(logging.INFO), pytest.raises(SourceMissing, match="too small") as refused:
        _check_sizes(*_on_the_whole_screen(500, 334))

    assert refused.value.asset_ids == {"p1"}  # the group's own photo has no smaller place to go to
    assert "without 1 of its pictures: each is too small" in caplog.text


def test_a_picture_shown_at_less_than_twice_its_size_stays():
    _check_sizes(*_on_the_whole_screen(2000, 1336))
