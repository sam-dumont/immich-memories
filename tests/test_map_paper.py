"""A map's paper is drawn a few rows at a time, and that never shows."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from immich_memories.route_map.ink import Text
from immich_memories.route_map.words import write
from immich_memories.titles import map_paper
from immich_memories.titles.map_look import BLUE, ON_PAPER
from immich_memories.titles.map_relief import Under


def _land(high: int = 90, wide: int = 160) -> Image.Image:
    noise = np.random.default_rng(3).integers(0, 255, (high, wide, 3), np.uint8)
    return Image.fromarray(noise)


def _ground(near: float, high: int = 90, wide: int = 160) -> Under:
    draw = np.random.default_rng(4)
    layers = draw.integers(0, 255, (high, wide, 4), np.uint8)
    return Under(layers, draw.integers(0, 255, (high, wide), np.uint8), near, True)


@pytest.mark.parametrize("known", ["nothing", "hills", "from close by", "two of them"])
def test_the_rows_it_is_drawn_in_never_show(monkeypatch, known: str):
    ground = {
        "nothing": None,
        "hills": _ground(0.7),
        "from close by": _ground(0.0),
        "two of them": _ground(0.4)._replace(around=_ground(1.0)),
    }[known]
    drawn = set()
    for rows in (7, 32, 1000):
        monkeypatch.setattr(map_paper, "_ROWS", rows)
        drawn.add(map_paper.on_paper(_land(), BLUE, ground).tobytes())

    assert len(drawn) == 1


def test_hills_that_no_longer_count_leave_only_their_waters():
    """From close by the hills are gone, and drawing them anyway changes nothing."""
    ground = _ground(0.0)
    flat = ground._replace(layers=ground.layers * np.array([0, 1, 0, 0], np.uint8))

    one, other = (map_paper.on_paper(_land(), BLUE, some).tobytes() for some in (ground, flat))

    assert one == other


@pytest.mark.parametrize("down", [0, 40.5, 41.5, 180.0])
def test_words_low_on_a_frame_are_the_words_of_a_whole_frame(down: float):
    def written(*words: Text) -> np.ndarray:
        frame = np.full((216, 384, 3), 200, np.uint8)
        write(frame, [(line, 1.0) for line in words], ON_PAPER)
        return frame

    low, corner = Text("Somewhere", (200.0, down), 13, "Medium"), Text("O", (2, 2), 12)
    alone, beside, first = written(low), written(low, corner), written(corner)

    assert (alone != 200).any()
    # The rows of the other word aside, both are the same.
    assert (alone[24:] == beside[24:]).all() and (first[24:] == 200).all()
