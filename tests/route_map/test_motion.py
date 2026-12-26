"""When a route map moves, and that it stands still under a picture."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.motion import Moments, flown

TIMES = np.arange(0, 11, 1 / 30)


def test_every_picture_stands_still_for_two_seconds_at_least():
    moments = Moments.of([2.0, 4.8, 9.0], 11.5, 14.0)

    stood = [goes - enters for enters, goes in zip(moments.enters, moments.goes, strict=True)]

    assert min(stood) >= 2.0


def test_the_marker_and_the_camera_stand_still_under_a_picture():
    moments = Moments.of([2.0, 5.0], 8.0, 11.0)

    moments, ride = moments.ridden([3000, 4000, 5000])
    travelled = ride.clock(TIMES)
    heights = np.array([moments.height(time) for time in TIMES])

    for enters, goes, stop in zip(moments.enters, moments.goes, (3000, 7000), strict=True):
        under = (enters <= TIMES) & (goes >= TIMES)
        assert np.allclose(travelled[under], stop)
        assert np.allclose(heights[under], 0, atol=1e-9)


def test_the_route_goes_from_its_start_to_its_end_and_never_back():
    moments = Moments.of([2.0, 5.0], 8.0, 11.0)

    travelled = moments.ridden([3000, 0, 9000])[1].clock(TIMES)

    assert travelled[0] == 0 and travelled[-1] == pytest.approx(12_000)
    assert np.diff(travelled).min() >= -1e-6


def test_the_whole_route_is_in_view_at_both_ends_and_rests_there():
    moments = Moments.of([2.0], 5.0, 8.0)

    assert moments.height(0) == moments.height(moments.rests) == moments.height(8.0) == 1
    assert 8.0 - moments.rests >= 1.0


@pytest.mark.parametrize(
    ("enters", "leaves", "seconds"), [([], 3, 6), ([3, 2], 5, 8), ([2], 1, 8), ([2], 6, 6)]
)
def test_moments_that_make_no_sense_are_refused(enters, leaves, seconds):
    with pytest.raises(ValueError, match="route map"):
        Moments.of(enters, leaves, seconds)


def test_the_camera_flies_calmly_over_a_route_full_of_bends():
    """The marker zigzags every tenth of a second; the camera never jerks."""
    moments = Moments.of([2.0, 5.0], 8.0, 11.0)
    bends = 40 * np.sin(TIMES * 40) * (moments.goes[0] < TIMES) * (TIMES < 5)
    values = np.interp(TIMES, [moments.goes[0], 5.0], [0, 900]) + bends

    flight = flown(values, TIMES, moments.ways())

    speed = np.diff(flight)
    assert np.abs(np.diff(speed)).max() < 8 < np.abs(np.diff(values, 2)).max()
    assert np.abs(flight - values).max() < 200
    under = (TIMES >= 5) & (TIMES <= 8)
    assert np.allclose(flight[under], 900)
