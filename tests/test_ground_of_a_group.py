"""How the HDR film tests find the ground of a group, whatever pictures stand on it."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from tests.integration.features.hdr_films import ground_of

# In codes of 1024, as a finished PQ film has them.
_GROUND = (454, 524, 517)
_DARK, _GREEN, _GREY = (199, 533, 520), (349, 477, 566), (416, 512, 512)
# A light photo with a gain map: lighter than the white of paper.
_BRIGHT = (598, 503, 514)


def _group(pictures: list[tuple[int, int, int]]) -> np.ndarray:
    """An upright frame with nine tilted pictures in rows of three, close together, some of them
    over its edge, each with a soft shadow."""
    frame = np.full((1280, 720, 3), _GROUND, np.float32)
    corners = [
        cv2.boxPoints(((130 + 250 * (n % 3) - 40 * (n // 3), 260 + 375 * (n // 3)), (228, 350), -8))
        for n in range(len(pictures))
    ]
    shadow = np.zeros(frame.shape[:2], np.float32)
    for around in corners:
        cv2.fillConvexPoly(shadow, (around + (0, 10)).astype(np.int32), 1.0)
    frame[..., 0] -= 40 * cv2.GaussianBlur(shadow, (0, 0), 14)
    for around, picture in zip(corners, pictures, strict=True):
        cv2.fillConvexPoly(frame, around.astype(np.int32), picture)
    return frame.round().astype(np.int32)


@pytest.mark.parametrize(
    "pictures",
    [
        [_DARK, _GREEN, _GREY, _BRIGHT, _GREEN, _DARK, _GREY, _GREEN, _DARK],
        # Side by side and one above the other, in more rows and columns than the ground.
        [_BRIGHT, _BRIGHT, _BRIGHT, _BRIGHT, _GREEN, _DARK, _BRIGHT, _GREY, _DARK],
        [_BRIGHT] * 9,
    ],
)
def test_the_ground_is_found_whatever_pictures_stand_on_it(pictures):
    assert np.abs(ground_of(_group(pictures)) - _GROUND).max() <= 3
