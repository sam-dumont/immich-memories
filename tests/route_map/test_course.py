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


def test_pieces_are_never_joined():
    first, second = winding(4), winding(4, start_km=9)
    course = course_of(first, second)

    pieces = course.between(0, course.length)

    assert len(pieces) == 2
    longest = max(np.hypot(*np.diff(piece, axis=0).T).max() for piece in pieces)
    assert longest < 60
    assert course.joins == pytest.approx((first.metres,), abs=1)


def test_a_part_of_the_route_starts_and_ends_where_asked():
    course = course_of(winding(10))

    (part,) = course.between(2000, 5000)

    assert np.hypot(*np.diff(part, axis=0).T).sum() == pytest.approx(3000, rel=0.01)
    assert part[0] == pytest.approx(np.array(course.at(2000)))
    assert course.between(5000, 5000) == []


def test_without_altitudes_there_is_no_profile():
    assert course_of(winding(5, heights=False)).altitudes is None
    assert course_of(winding(5), winding(5, start_km=6, heights=False)).altitudes is None


def test_a_moment_is_a_place_on_the_route():
    line = winding(10)
    course = course_of(line)

    assert course.metres_at(float(line.times[100])) == pytest.approx(line.along()[100], abs=5)
