"""The main person's outline, from patches that are unlike the photo's own background."""

from __future__ import annotations

import numpy as np

from immich_memories.photos.main_outline import main_outline

_ROWS, _COLUMNS = 16, 24
HEAD = (0.45, 0.25, 0.5, 0.33)


def _photo(*people: tuple[slice, slice]) -> np.ndarray:
    """A photo whose sky and grass differ, with patches of something else on it."""
    noise = np.random.default_rng(0)
    kinds = np.zeros((_ROWS, _COLUMNS), int)
    kinds[_ROWS // 2 :] = 1
    for place in people:
        kinds[place] = 2
    features = np.eye(8, dtype=np.float32)[kinds]
    features += noise.normal(0, 0.03, features.shape).astype(np.float32)
    return features / np.linalg.norm(features, axis=2, keepdims=True)


def test_a_person_reaches_as_far_as_what_they_ride():
    outline = main_outline(_photo((slice(4, 13), slice(8, 15))), HEAD, [])

    assert outline is not None and outline.head == HEAD
    left, _, right, bottom = outline.around
    assert abs(left - 8 / _COLUMNS) < 0.05
    assert abs(right - 15 / _COLUMNS) < 0.05
    assert abs(bottom - 13 / _ROWS) < 0.07


def test_what_stands_apart_from_them_is_not_theirs():
    apart = (slice(6, 12), slice(20, 23))

    outline = main_outline(
        _photo((slice(4, 13), slice(9, 13)), apart), HEAD, [(0.86, 0.38, 0.9, 0.45)]
    )

    assert outline is not None and outline.around[2] < 0.65


def test_a_close_up_has_no_background_to_tell_them_from():
    assert main_outline(_photo(), (0.3, 0.2, 0.6, 0.7), []) is None
