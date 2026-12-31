"""What moves by itself in a video, whatever the camera does."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.analysis.clips.own_movement import own_movement

WIDE, HIGH = 160, 90


def _scene():
    noise = np.random.default_rng(3).integers(0, 255, (HIGH * 3 // 6, WIDE * 3 // 6), np.uint8)
    return cv2.resize(noise, (WIDE * 3, HIGH * 3), interpolation=cv2.INTER_CUBIC)


def _seen(scene, *, x=0.0, zoom=1.0, turn=0.0):
    about = cv2.getRotationMatrix2D((WIDE * 1.5, HIGH * 1.5), turn, zoom)
    about[:, 2] -= (WIDE + x, HIGH)
    return cv2.warpAffine(scene, about, (WIDE, HIGH), flags=cv2.INTER_LINEAR)


@pytest.mark.parametrize(
    "camera",
    [
        pytest.param({}, id="still"),
        pytest.param({"x": 2.0}, id="pans"),
        pytest.param({"zoom": 1.02}, id="walks-closer"),
        pytest.param({"turn": 1.0}, id="turns"),
    ],
)
def test_the_camera_is_not_something_that_happens(camera):
    scene = _scene()
    alone = own_movement(_seen(scene), _seen(scene, **camera))
    passing = _seen(scene, **camera)
    before = _seen(scene)
    before[30:60, 40:70], passing[30:60, 46:76] = _scene()[:30, :30], _scene()[:30, :30]
    assert alone < 0.1
    assert own_movement(before, passing) > max(0.2, 4 * alone)


def test_a_plain_sky_has_nothing_to_follow():
    plain = np.full((HIGH, WIDE), 120, np.uint8)
    assert own_movement(plain, plain) == 0.0
