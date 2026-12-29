"""An opening is found on a photo by its pixels, and on one that has none nothing is."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.photos.openings import level_line, opening_on
from tests.drawn_openings import HIGH, HORIZON, WIDE, arch, grain, mask, through, view


def _same_area(one: np.ndarray, other: np.ndarray) -> float:
    first, second = mask(one), mask(other)
    return float((first & second).sum() / (first | second).sum())


def test_an_arch_like_the_approved_one_is_found_to_the_pixel():
    seen = opening_on(through(arch(), view()))

    assert seen is not None
    assert _same_area(seen.outline, arch()) >= 0.99
    assert seen.sill > 20
    assert seen.line == pytest.approx((HORIZON, HORIZON), abs=0.01)


def test_a_doorway_with_a_straight_top_is_found():
    door = np.array([[0.3, 0.95], [0.3, 0.12], [0.74, 0.12], [0.74, 0.95]])

    seen = opening_on(through(door, view()))

    assert seen is not None
    assert _same_area(seen.outline, door) >= 0.97


def test_a_view_that_leans_has_a_line_that_leans():
    seen = opening_on(through(arch(), view(tilt=0.03)))

    assert seen is not None and seen.line is not None
    left, right = seen.line
    assert right - left == pytest.approx(0.03, abs=0.01)


def test_a_view_without_a_level_line_has_none():
    leaves = np.random.default_rng(2).integers(90, 256, (HIGH // 12, WIDE // 12, 3), np.uint8)
    picture = cv2.resize(leaves, (WIDE, HIGH), interpolation=cv2.INTER_NEAREST)

    assert level_line(picture) is None


def _receipt():
    """White paper with a ruled line across it and lines of print."""
    picture = np.full((HIGH, WIDE, 3), (225, 230, 232), np.float32)
    for row in (180, 220, 260, 520, 560):
        picture[row : row + 9, 200:540:14] = 90
    picture[round(HORIZON * HIGH) :][:5] = 170
    return grain(picture)


def _screen():
    """A list on a small screen: every other row is of another blue."""
    picture = np.full((HIGH, WIDE, 3), (200, 150, 110), np.float32)
    for row in range(0, HIGH, 88):
        picture[row : row + 44] = (240, 215, 190)
    return grain(picture)


@pytest.mark.parametrize("shown", [_receipt(), _screen()], ids=["receipt", "screen"])
def test_a_line_on_one_surface_is_no_horizon(shown):
    """Paper and screens are light things with a sharp edge too. What is far away has a sky over
    its line and something else under it."""
    sheet = np.array([[0.22, 0.62], [0.22, 0.12], [0.8, 0.12], [0.8, 0.62]])

    seen = opening_on(through(sheet, shown))

    assert level_line(shown, sheet) is not None
    assert seen is not None and seen.line is None


def test_a_floor_that_goes_on_through_it_leaves_no_clear_lower_edge():
    """What is drawn as a railing decides: the same doorway over one floor has none."""
    door = np.array([[0.3, 0.9], [0.3, 0.12], [0.74, 0.12], [0.74, 0.9]])
    with_sill = through(door, view())
    no_sill = with_sill.copy()
    floor = round(0.8 * HIGH)
    no_sill[floor:] = grain(np.full((HIGH - floor, WIDE, 3), (120, 130, 140), np.float32))

    clear, unclear = opening_on(with_sill), opening_on(no_sill)

    assert clear is not None and clear.sill > 20
    assert unclear is None or unclear.sill < 10


@pytest.mark.parametrize(
    "picture",
    [
        pytest.param(view(), id="a beach without an arch"),
        pytest.param(np.zeros((HIGH, WIDE, 3), np.uint8), id="a black picture"),
        pytest.param(through(arch(), view(), wall=(200, 205, 210)), id="a light wall"),
        pytest.param(through(arch(), view() // 4), id="a dark room behind it"),
        pytest.param(through(arch(left=0.0, right=0.7), view()), id="cut off at the side"),
        pytest.param(through(arch(), view(), wall=(140, 60, 40)), id="a blue sky around it"),
    ],
)
def test_what_is_no_opening_onto_a_view_is_left_alone(picture):
    assert opening_on(picture) is None
