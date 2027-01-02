"""Where the last climb ends when the recorder keeps running over the top."""

from dataclasses import replace

import pytest

from immich_memories.route_map.climbs import Climb, detected_climbs, summit_finish
from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import Passed
from immich_memories.route_map.names_on_route import names_on_route
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.totals import parts_of
from immich_memories.tracks.routes import RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from tests.route_map.test_named_ways import way
from tests.route_map.test_totals import DAY


def test_a_long_finish_keeps_its_grade_and_stops_at_the_crest_before_the_descent():
    course, [line] = way((0, -30), (0, 0.6, 0.9, 1), (100, 100, 460, 400), kilometres=15)
    piece = RoutePiece(DAY.day, line, TrackPart("t", 0.0, line.start, line.end))
    day = replace(DAY, pieces=(piece,), sport=SportFamily.RIDE, metres=course.length)
    [climb] = detected_climbs(course)
    resort = Passed(frozenset({"resort"}), "Nearby resort", climb.until, None, 500)

    found = names_on_route(day, course, "en", [resort], [], [])
    [(part, label)] = parts_of(day, course, "en", 1, found.climbs)

    assert part.until == climb.until == pytest.approx(course.length - 1500, abs=20)
    assert part.metres == pytest.approx(4500, abs=20)
    assert label.startswith("Climb") and "8%" in label
    assert "Nearby resort" not in label


def test_a_small_rise_on_the_way_down_does_not_hide_the_crest():
    course, _ = way((0, -30), (0, 0.6, 0.9, 0.97, 1), (100, 100, 460, 365, 402), kilometres=15)
    climbs = detected_climbs(course)
    major, minor = climbs
    assert minor.rise < 100

    finish = summit_finish(course, climbs, [])

    assert finish and (finish.since, finish.until) == (major.since, major.until)


def test_a_separate_recording_after_the_crest_does_not_make_it_the_finale():
    _, [first] = way((0, -30), (0, 1), (100, 460), kilometres=4)
    _, [second] = way((0, -31), (0, 1), (100, 100), kilometres=1)
    lines = [first, replace(second, times=second.times + 20_000)]
    course = Course.of(lines, Plane.around(lines))
    assert detected_climbs(course)
    assert summit_finish(course, detected_climbs(course), []) is None


@pytest.mark.parametrize(
    ("metres", "rise", "tail", "drop", "kept"),
    [
        (3_000, 300, 2_000, 80, True),
        (3_000, 300, 2_001, 0, False),
        (2_999, 300, 401, 0, False),
        (3_000, 299, 401, 0, False),
        (2_000, 100, 400, 30, True),
        (2_000, 100, 400, 31, False),
        (2_000, 99, 0, 0, False),
    ],
)
def test_only_a_major_climb_allows_two_kilometres_past_its_crest(metres, rise, tail, drop, kept):
    course, _ = way((0, -30), (0, 1), (100, 500 - drop))
    top = course.length - tail
    climb = Climb("", top - metres, top, rise, 500)
    finish = summit_finish(course, [climb], [])
    assert (finish is not None) is kept
    if finish:
        assert finish.until == top and not finish.name


def test_a_known_climb_keeps_its_name_without_a_second_label():
    course, _ = way((0, -30), (0, 0.9, 1), (100, 900, 810), kilometres=15)
    [climb] = detected_climbs(course)
    assert summit_finish(course, [climb], [climb._replace(name="Known pass")]) is None


def test_a_summit_finish_can_outweigh_an_earlier_named_pass_without_borrowing_a_name():
    course, [line] = way(
        (0.0, -30.0),
        (0, 0.1, 0.2, 0.25, 0.5, 0.9, 1),
        (300, 900, 300, 600, 300, 300, 1200),
        kilometres=100,
    )
    piece = RoutePiece(DAY.day, line, TrackPart("t", 0.0, line.start, line.end))
    day = replace(DAY, pieces=(piece,), sport=SportFamily.RIDE, metres=course.length)
    passed = [
        Passed(frozenset({"pass"}), "Earlier pass", 10000, 900),
        Passed(frozenset({"resort"}), "Nearby resort", course.length, None, 500),
    ]
    names = names_on_route(day, course, "en", passed, [], [])
    best = parts_of(day, course, "en", 2, names.climbs)
    assert any("Earlier pass" in label for _, label in best)
    assert any(
        "Climb" in label and "9%" in label and part.until == course.length for part, label in best
    )
    assert all("Nearby resort" not in label for _, label in best)
