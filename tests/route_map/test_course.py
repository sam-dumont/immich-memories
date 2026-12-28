"""A day's lines on the ground: distances, places, and pieces that stay apart."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.course import Course, Plane
from tests.route_map.scenes import winding


def course_of(*lines) -> Course:
    return Course.of(lines, Plane.around(lines))


def test_a_metre_on_the_map_is_a_metre():
    line = winding(10)
    course = course_of(line)

    drawn = float(np.hypot(np.diff(course.x), np.diff(course.y)).sum())

    assert course.length == pytest.approx(line.metres)
    assert drawn == pytest.approx(line.metres, rel=0.005)


def test_north_is_up_and_the_map_is_centred():
    course = course_of(winding(10))
    x0, y0, x1, y1 = course.box

    assert course.y[0] > course.y[-1]
    assert (x0 + x1, y0 + y1) == pytest.approx((0, 0), abs=15)


def test_without_altitudes_there_is_no_profile():
    assert course_of(winding(5, heights=False)).altitudes is None
    assert course_of(winding(5), winding(5, start_km=6, heights=False)).altitudes is None
