"""Whether a scene goes by the camera, or stands still."""

from __future__ import annotations

import numpy as np

from immich_memories.analysis.clips.scene_streams import goes_by
from tests.walking_figures import walk_past

RATE = 7.5


def _walk(seconds=3.0, speed=0.022):
    return walk_past(seconds, (170, 120, 90), speed=speed)[::4]


def test_a_scene_is_known_to_go_by_or_not():
    assert goes_by(_walk(), RATE).all()
    assert not goes_by(_walk(speed=0.0), RATE).any()


def test_it_goes_by_up_to_where_it_stops():
    moves = _walk()
    stops = np.concatenate([moves, np.repeat(moves[-1:], 30, 0)])

    goes = goes_by(stops, RATE)

    assert goes[: len(moves)].all() and not goes[len(moves) + 8 :].any()


def test_less_than_a_second_says_nothing():
    assert not goes_by(_walk(0.5), RATE).any()
