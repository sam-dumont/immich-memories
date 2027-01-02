"""One person's outline on a photo, and how alike two of them are."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.photos.body_outlines import (
    Body,
    body_of,
    how_large,
    likeness,
    read_body,
    written_body,
)

_GRID = 78


def _seen(*people: tuple[float, float, float, float], score: float = 0.9, shape=None):
    """What the model says of a photo with these people, each filling its box unless `shape` draws it."""
    masks = np.full((len(people), _GRID, _GRID), -5.0, np.float32)
    boxes = np.zeros((len(people), 4), np.float32)
    for row, (left, top, right, bottom) in enumerate(people):
        boxes[row] = ((left + right) / 2, (top + bottom) / 2, right - left, bottom - top)
        area = tuple(
            slice(round(a * _GRID), round(b * _GRID)) for a, b in ((top, bottom), (left, right))
        )
        masks[row][area] = 5.0
        if shape is not None:
            masks[row] = np.where(shape(row), 5.0, -5.0)
    return np.full(len(people), score, np.float32), boxes, masks


def _face(left: float, top: float, right: float, bottom: float, high: float = 0.12):
    middle = (left + right) / 2
    return middle - 0.05, top, middle + 0.05, top + high * (bottom - top) / 0.6


def _standing(left=0.4, top=0.2, right=0.6, bottom=0.8, size=(900, 1200)) -> Body:
    box = (left, top, right, bottom)
    body = body_of(_seen(box), _face(*box), size)
    assert body is not None
    return body


def test_the_same_pose_is_alike_wherever_and_however_large_it_is():
    # On the lines of the model's grid, which would round them differently.
    near = _standing(*(n / _GRID for n in (24, 6, 48, 70)))
    far = _standing(*(n / _GRID for n in (50, 30, 62, 62)))
    assert likeness(near, far) > 0.9


def test_another_pose_is_not_alike():
    # Sitting: as wide as high.
    assert likeness(_standing(), _standing(0.2, 0.3, 0.8, 0.75)) < 0.6


def test_a_body_the_photo_cuts_off_is_only_like_another_one_cut_off_there():
    whole, cut = _standing(0.4, 0.2, 0.6, 0.8), _standing(0.4, 0.4, 0.6, 1.0)
    assert cut.cut and not whole.cut
    assert likeness(whole, cut) == 0
    assert likeness(cut, cut) == pytest.approx(1)


@pytest.mark.parametrize(
    "box",
    [
        pytest.param((0.0, 0.2, 0.2, 0.8), id="cut at the side"),
        pytest.param((0.4, 0.0, 0.6, 0.6), id="cut at the top"),
        pytest.param((0.45, 0.4, 0.55, 0.55), id="too small to draw"),
    ],
)
def test_nobody_is_shown_cut_in_half_or_tiny(box):
    assert body_of(_seen(box), _face(*box), (900, 1200)) is None


def test_the_body_under_the_face_is_taken_and_a_crowd_is_not():
    left, right = (0.1, 0.2, 0.3, 0.8), (0.6, 0.2, 0.8, 0.8)
    # Two of the same size: whoever stands beside would come and go with every cut.
    assert body_of(_seen(left, right), _face(*right), (900, 1200)) is None
    small = (0.1, 0.4, 0.2, 0.7)
    body = body_of(_seen(small, right), _face(*right), (900, 1200))
    assert body is not None and body.left == pytest.approx(0.6)


def test_no_body_without_one_the_model_is_sure_of_or_under_the_face():
    box = (0.4, 0.2, 0.6, 0.8)
    assert body_of(_seen(box, score=0.4), _face(*box), (900, 1200)) is None
    assert body_of(_seen(box), (0.05, 0.2, 0.1, 0.25), (900, 1200)) is None
    assert body_of(_seen(), _face(*box), (900, 1200)) is None


def test_a_body_comes_back_as_it_was_written():
    body = _standing()
    assert read_body(written_body(body)) == body


def test_how_large_the_people_are_counts_each_of_them_once():
    boxes = [
        [0.5, 0.5, 0.2, 0.8],
        [0.51, 0.5, 0.2, 0.78],
        [0.2, 0.4, 0.1, 0.1],
        [0.8, 0.5, 0.3, 0.3],
    ]
    seen = np.array([0.9, 0.7, 0.8, 0.1]), np.array(boxes), np.zeros((4, 2, 2))
    assert how_large(seen) == pytest.approx([0.4, 0.1])
