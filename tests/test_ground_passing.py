"""The ground under somebody: which way it goes by, that it stays, or that nobody can tell."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.analysis.clips.ground_passing import (
    GROUND_RATE,
    GroundPassing,
    ground_passing,
    walk_the_same_way,
)
from tests.walking_figures import figure_on, walk_away, walk_past

GRASS = (110, 150, 80)
# Where the drawn figure is, and a third of the picture above its feet is ground to look at.
TOP, HIGH = 0.35, 0.45
BOX = np.array([0.4, TOP, 0.6, TOP + 0.96 * HIGH])


def _passing(frames, box=BOX):
    return GroundPassing(ground_passing(frames, np.tile(box, (len(frames), 1))))


def _usual(frames, box=BOX):
    return _passing(frames, box).until(2.0)


def test_it_comes_towards_somebody_seen_from_behind():
    right, down = _usual(walk_away(2, GRASS))

    # Six rows a picture, for somebody who is 207 rows high.
    assert down == pytest.approx(6 * GROUND_RATE / (0.96 * HIGH * 480), rel=0.05)
    assert abs(right) < 0.02


def test_it_passes_sideways_under_somebody_seen_from_the_side():
    right, down = _usual(walk_past(2, GRASS))

    assert right < -0.7 and abs(down) < 0.02


@pytest.mark.parametrize("speed", [0.022, 0.09], ids=["a walk", "a fast road"])
def test_the_same_way_is_the_same_way_at_any_pace(speed):
    walk, other = _usual(walk_past(2, GRASS)), _usual(walk_past(2, GRASS, speed=speed))

    assert walk_the_same_way(walk, other)


def test_the_opposite_way_and_another_way_are_told_apart():
    there, away = walk_past(2, GRASS), _usual(walk_away(2, GRASS))

    assert not walk_the_same_way(_usual(there), _usual(there[:, :, ::-1]))
    assert not walk_the_same_way(_usual(there), away)
    assert walk_the_same_way(away, away)


def _turned(degrees, pace=1.0):
    return pace * np.array([np.sin(np.radians(degrees)), np.cos(np.radians(degrees))])


def test_somebody_who_goes_half_sideways_does_not_walk_on_straight_ahead():
    """Seen half from the side, and then from behind: they turn at the cut."""
    ahead = _turned(0)

    assert walk_the_same_way(_turned(-25), ahead)
    assert walk_the_same_way(_turned(25, pace=0.5), ahead)
    assert not walk_the_same_way(_turned(-45), ahead)
    assert not walk_the_same_way(_turned(45, pace=0.5), ahead)


def _stands_there(seconds):
    """Somebody stands on the grass, and the camera swings past them."""
    ground = walk_past(1, GRASS, size=(600, 480), speed=0.0, place=(-1, 0.35, 0.45))[0]
    frames, boxes = [], []
    for n in range(round(seconds * GROUND_RATE)):
        middle = 0.7 - 0.006 * n
        left = round(1.62 * n)
        frame = ground[:, left : left + 270].copy()
        figure_on(frame, middle, TOP, HIGH, 0.0, 0.0)
        frames.append(frame)
        boxes.append([middle - 0.1, TOP, middle + 0.1, TOP + 0.96 * HIGH])
    return np.stack(frames), np.array(boxes)


def test_it_stays_under_somebody_who_stands_there_while_the_camera_moves():
    stands = GroundPassing(ground_passing(*_stands_there(2.0))).until(2.0)

    assert np.linalg.norm(stands) < 0.1
    assert not walk_the_same_way(stands, stands)


def test_on_plain_ground_nobody_can_tell():
    """No movement of zero: that would be somebody who stands there."""
    plain = np.full((60, 480, 270, 3), 200, np.uint8)

    assert not np.isfinite(_passing(plain).steps).any()
    assert _usual(plain) is None
    assert not walk_the_same_way(None, _usual(walk_past(2, GRASS)))


def test_it_is_not_looked_at_where_nobody_is():
    frames = walk_past(2, GRASS)
    boxes = np.tile(BOX, (len(frames), 1))
    boxes[20:] = np.nan

    steps = ground_passing(frames, boxes)

    assert np.isfinite(steps[:19]).all() and np.isnan(steps[19:]).all()
    assert GroundPassing(steps).since(1.0) is None


def test_before_the_cut_and_after_it_are_two_stretches():
    steps = np.concatenate([np.tile([0.0, 1.0], (60, 1)), np.tile([1.0, 0.0], (60, 1))])
    passing = GroundPassing(steps)

    assert passing.until(2.0) == pytest.approx([0, 1])
    assert passing.since(2.0) == pytest.approx([1, 0])
    assert passing.until(0.1) is None and passing.since(3.9) is None
