"""Where one person stands on the screen through a whole run of their pictures."""

from __future__ import annotations

import pytest

from immich_memories.photos.body_outlines import Body
from immich_memories.processing.group_person import Framed, Stand, stand_for

_WIDE, _UPRIGHT = (1920.0, 1080.0), (1080.0, 1920.0)
_PHONE = 3 / 4


def _framed(top: float, bottom: float, middle: float = 0.5, aspect: float = _PHONE) -> Framed:
    return Framed(aspect, Body(middle - 0.12, top, middle + 0.12, bottom, bottom > 0.985, b""))


def _on_screen(canvas, one: Framed, stand: Stand):
    """The photo's edges on the screen, in shares of it: left, top, right, bottom."""
    pose = stand.pose(0, one, canvas)
    left, top = pose.x - pose.width / 2, pose.y - pose.height / 2
    return (
        left / canvas[0],
        top / canvas[1],
        (left + pose.width) / canvas[0],
        (top + pose.height) / canvas[1],
    )


@pytest.mark.parametrize("canvas", [_WIDE, _UPRIGHT])
def test_everyone_stands_on_the_same_spot_at_the_same_height(canvas):
    pictures = [_framed(0.1, 0.9), _framed(0.3, 0.8, 0.55), _framed(0.2, 0.85, 0.45)]
    stand = stand_for(pictures, canvas)
    assert stand is not None
    for one in pictures:
        left, top, right, bottom = _on_screen(canvas, one, stand)
        assert top + (bottom - top) * one.body.top == pytest.approx(stand.top)
        assert (bottom - top) * one.body.height == pytest.approx(stand.height)
        assert left + (right - left) * one.body.middle == pytest.approx(stand.middle)


@pytest.mark.parametrize("canvas", [_WIDE, _UPRIGHT])
def test_the_whole_person_is_on_the_screen(canvas):
    pictures = [_framed(0.03, 0.95), _framed(0.3, 0.8), _framed(0.1, 0.9)]
    stand = stand_for(pictures, canvas)
    assert stand is not None
    assert stand.top >= 0 and stand.top + stand.height <= 1


def test_a_wide_film_shows_no_edge_above_or_below():
    pictures = [_framed(0.03, 0.95), _framed(0.3, 0.8), _framed(0.1, 0.9)]
    stand = stand_for(pictures, _WIDE)
    assert stand is not None
    for one in pictures:
        _, top, _, bottom = _on_screen(_WIDE, one, stand)
        assert top <= 1e-6 and bottom >= 1 - 1e-6


@pytest.mark.parametrize(
    "pictures",
    [
        [_framed(0.1, 0.9), _framed(0.3, 0.8, 0.55)],
        # Little room above one of them, much above the other.
        [_framed(0.06, 0.8), _framed(0.25, 0.9)],
        [_framed(0.05, 0.75), _framed(0.2, 1.0)],
    ],
)
def test_an_upright_film_shows_no_edge_of_a_photo_at_all(pictures):
    stand = stand_for(pictures, _UPRIGHT)
    assert stand is not None
    for one in pictures:
        left, top, right, bottom = _on_screen(_UPRIGHT, one, stand)
        assert left <= 1e-6 and right >= 1 - 1e-6
        assert top <= 1e-6 and bottom >= 1 - 1e-6


def test_somebody_the_photo_cuts_off_stands_on_the_bottom_of_the_screen():
    stand = stand_for([_framed(0.3, 1.0), _framed(0.2, 1.0)], _WIDE)
    assert stand is not None
    assert stand.top + stand.height == pytest.approx(1)


def test_no_place_for_pictures_that_share_none():
    # One touches the top of the photo almost, the other its bottom: one of them shows an edge.
    assert stand_for([_framed(0.006, 0.9), _framed(0.1, 0.984)], _WIDE) is None
