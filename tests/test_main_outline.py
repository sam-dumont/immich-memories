"""The main person's outline, from patches that are unlike the photo's own background."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.photos.main_outline import main_outline, main_thing, whole_heads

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


@pytest.mark.parametrize(
    "where",
    [(slice(3, 12), slice(4, 9)), (slice(5, 14), slice(15, 21)), (slice(9, 12), slice(2, 21))],
    ids=["upright", "low on the right", "long"],
)
def test_a_photo_without_people_is_of_the_largest_thing_on_it(where):
    """A dog, a boat, a tower: nothing here knows which."""
    speck = (slice(2, 3), slice(22, 23))

    thing = main_thing(_photo(where, speck))

    rows, columns = where
    assert thing == pytest.approx(
        (columns.start / _COLUMNS, rows.start / _ROWS, columns.stop / _COLUMNS, rows.stop / _ROWS),
        abs=0.07,
    )


def test_a_head_at_the_edge_is_no_background():
    """Somebody cut off by the photo's edge would make everybody look usual."""
    people = (slice(8, 16), slice(8, 20))

    thing = main_thing(_photo(people), [(8 / _COLUMNS, 0.9, 20 / _COLUMNS, 1.0)])

    assert thing == pytest.approx((8 / _COLUMNS, 0.5, 20 / _COLUMNS, 1.0), abs=0.07)


def test_a_photo_with_nothing_on_it_is_of_a_speck_at_most():
    """So small that every crop has room for it."""
    left, top, right, bottom = main_thing(_photo())

    assert (right - left) * (bottom - top) < 0.03


@pytest.mark.parametrize("above", [0, 1, 2, 3], ids=["bare", "hair", "hat", "a tall hat"])
def test_a_head_ends_where_what_is_on_it_does_and_never_more_than_a_face_higher(above):
    left, top, right, bottom = 10 / _COLUMNS, 6 / _ROWS, 13 / _COLUMNS, 8 / _ROWS

    ((_, crown, *_),) = whole_heads(
        _photo((slice(6 - above, 13), slice(9, 14))), [(left, top, right, bottom)]
    )

    assert crown == pytest.approx(max(6 - above, 4) / _ROWS)


def test_a_head_that_fills_the_photo_stays_as_it_is():
    close = (0.0, 0.0, 1.0, 1.0)

    assert whole_heads(_photo(), [close]) == (close,)


def test_a_head_filling_the_photo_leaves_no_background_for_another_subject():
    assert main_thing(_photo(), [(0.01, 0.01, 0.99, 0.99)]) is None
