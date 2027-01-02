"""A pass reached on the way down is a place, without a climb to describe."""

from dataclasses import replace

import pytest

from immich_memories.generate_route_map import _named_parts
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.names_on_route import names_on_route
from immich_memories.tracks.routes import RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.test_named_ways import way
from tests.route_map.test_totals import DAY


def _walk(at=(0, 1), heights=(900, 300)):
    course, [line] = way((0, -30), at, heights)
    piece = RoutePiece(DAY.day, line, TrackPart("t", 0.0, line.start, line.end))
    day = replace(DAY, pieces=(piece,), sport=SportFamily.FOOT, metres=course.length)
    return day, course


PASS = Passed(frozenset({"pass"}), "Lower saddle", 18000, 360, away=3, links=25)


def test_a_pass_visited_after_two_climbs_keeps_both_and_has_no_grade_of_its_own():
    day, course = _walk((0, 0.25, 0.5, 0.75, 1), (300, 900, 300, 900, 300))
    earlier = [
        Passed(frozenset({"pass"}), "First saddle", 5000, 900),
        Passed(frozenset({"pass"}), "Second saddle", 15000, 900),
    ]
    visit = PASS._replace(height=540)
    found = names_on_route(day, course, "en", [*earlier, visit], [], [])
    assert [climb.name for climb in found.climbs] == [point.name for point in earlier]
    first, second, last = _named_parts(day, course, "en", 3, [], found)
    assert {first.part.name, second.part.name} == {point.name for point in earlier}
    assert last.part is None
    assert last.on_route and all(p.comes == visit.along for p in last.others)
    assert (last.name, last.comes) == (visit.name, visit.along)
    assert _named_parts(day, course, "en", 2, [], found) == [first, second]


def test_a_pass_on_a_descent_is_named_once_despite_an_alias_and_a_return_visit():
    day, course = _walk()
    alias = PASS._replace(name="Other spelling", along=17950, links=0)
    again = PASS._replace(along=18300, height=350, away=4)
    found = names_on_route(day, course, "en", [alias, PASS, again], [], [])
    assert not found.climbs
    [label] = _named_parts(day, course, "en", 3, [], found)
    assert (label.name, label.comes, label.part) == (PASS.name, PASS.along, None)


@pytest.mark.parametrize(
    "point",
    [
        PASS._replace(rough=True),
        PASS._replace(away=21),
        PASS._replace(height=500),
        PASS._replace(height=None),
        PASS._replace(kinds=frozenset({"mountain"})),
    ],
)
def test_a_visit_needs_a_precise_pass_and_matching_height(point):
    day, course = _walk()
    found = names_on_route(day, course, "en", [point], [], [])
    assert all(p.name != point.name for p in _named_parts(day, course, "en", 3, [], found))


def test_neither_of_two_equally_likely_names_is_a_safe_visit():
    day, course = _walk()
    other = PASS._replace(name="Another saddle", along=17950)
    found = names_on_route(day, course, "en", [other, PASS], [], [])
    assert not _named_parts(day, course, "en", 3, [], found)


def test_an_interpolated_height_in_a_recording_gap_cannot_confirm_a_pass():
    day, course = _walk()
    course = replace(course, height_gaps=((17950, 18050),))
    found = names_on_route(day, course, "en", [PASS], [], [])
    assert not _named_parts(day, course, "en", 3, [], found)
