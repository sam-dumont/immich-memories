"""The parts of a way worth pointing out: what went on for a while, and stood out from the rest."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.course import Course
from immich_memories.route_map.highlights import highlights_on
from immich_memories.route_map.plane import Plane
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.rules import SportFamily
from tests.test_route_passages import SHARES, outing


def found(at, metres, sport=SportFamily.RIDE, length_by=Source.DEVICE):
    """The parts of a way of 57 km, as shares of it: `metres` high at the shares `at`."""
    day = outing(5, SHARES)
    [piece] = day.pieces
    share = piece.line.along() / piece.line.metres
    line = replace(piece.line, altitudes=100 + np.interp(share, at, metres))
    day = replace(day, pieces=(replace(piece, line=line),), sport=sport, length_by=length_by)
    course = Course.of([line], Plane.around([line]))
    parts = highlights_on(day, course)
    return [(p.mean > 0, p.since / course.length, p.until / course.length) for p in parts]


def test_two_named_climbs_show_the_hardest_and_the_best_known_of_the_rest():
    from immich_memories.route_map.climbs import Climb

    day = outing(5, SHARES)
    lines = [piece.line for piece in day.pieces]
    course = Course.of(lines, Plane.around(lines))
    climbs = [
        Climb("Long", 0, 15000, 1200, links=2),
        Climb("Middle", 20000, 25000, 400, links=1),
        Climb("Known", 30000, 31000, 60, links=12),
    ]

    assert [part.name for part in highlights_on(day, course, climbs)] == ["Long", "Known"]


def test_a_dip_on_the_way_up_belongs_to_the_climb():
    [(up, since, until)] = found([0, 0.3, 0.45, 0.48, 0.6, 1], [0, 0, 800, 760, 1_500, 1_500])

    assert up
    assert (since, until) == (pytest.approx(0.3, abs=0.03), pytest.approx(0.6, abs=0.03))


def test_the_way_up_and_the_way_down_are_two_parts():
    ways = found([0, 0.5, 1], [0, 2_000, 0])

    assert [up for up, _, _ in ways] == [True, False]


@pytest.mark.parametrize(
    ("at", "metres"),
    [([0, 1], [0, 0]), ([0, 0.5, 0.55, 1], [0, 0, 300, 300]), ([0, 1], [0, 3_500])],
    ids=["flat", "over before it is read", "all of the way"],
)
def test_nothing_is_pointed_out_where_nothing_stands_out(at, metres):
    assert found(at, metres) == []


def test_a_lift_is_no_climb_and_a_doubtful_length_has_no_parts():
    up_and_down = [0, 0.5, 1], [0, 2_000, 0]

    assert [up for up, _, _ in found(*up_and_down, sport=SportFamily.SKI)] == [False]
    assert found(*up_and_down, length_by=Source.DOUBTFUL) == []


def paced(fast, *, sport=SportFamily.RIDE, drop=0.0):
    """An hour, the middle of it so many times as fast as the rest, going down by so much there."""
    slow = np.full(1_200, 6.0)
    speeds = np.concatenate((slow, slow * fast, slow))
    along = np.cumsum(speeds)
    heights = 500 - drop * np.clip((along - along[1_199]) / (along[2_399] - along[1_199]), 0, 1)
    line = Line(1e9 + np.arange(3_600.0), 45 + along / 111_195, np.full(3_600, 6.0), heights)
    [piece] = (day := outing(5, SHARES)).pieces
    day = replace(day, pieces=(replace(piece, line=line),), sport=sport, length_by=Source.DEVICE)
    return [p.what.value for p in highlights_on(day, Course.of([line], Plane.around([line])))]


def test_the_fastest_part_is_somebodys_own_doing():
    assert paced(1.6) == ["speed"]
    # Rolling down, on a walk nobody can time, and hardly any faster.
    assert paced(1.6, drop=200) == []
    assert paced(1.6, sport=SportFamily.FOOT) == []
    assert paced(1.1) == []


def test_a_way_up_that_was_not_recorded_is_no_climb():
    day = outing(5, SHARES)
    [piece] = day.pieces
    share = piece.line.along() / piece.line.metres
    line = replace(piece.line, altitudes=np.interp(share, [0.3, 0.6], [100.0, 1_600.0]))
    ridden, lifted = line, line.part((share < 0.32) | (share > 0.58))

    def ways(line):
        way = replace(day, pieces=(replace(piece, line=line),), length_by=Source.DEVICE)
        course = Course.of([line], Plane.around([line]))
        return [p.mean > 0 for p in highlights_on(way, course) if p.what.value == "height"]

    assert ways(ridden) == [True]
    assert ways(lifted) == []


def pushed(*parts, usual=180.0, column="powers"):
    """An hour and forty at one effort, with (minute, minutes, value) of another."""
    seconds = np.arange(6_000.0)
    values = np.full(6_000, usual)
    for minute, minutes, value in parts:
        values[int(minute * 60) : int((minute + minutes) * 60)] = value
    line = Line(
        seconds, 40 + seconds * 8 / 111_200, np.zeros(6_000), np.zeros(6_000), **{column: values}
    )
    day = outing(5, SHARES)
    day = replace(day, pieces=(replace(day.pieces[0], line=line),), length_by=Source.DEVICE)
    told = highlights_on(day, Course.of([line], Plane.around([line])))
    return [(p.what.value, round(p.since / 480), round(p.until / 480), round(p.mean)) for p in told]


@pytest.mark.parametrize(
    ("parts", "found"),
    [
        ([(20, 6, 340)], [("power", 20, 26, 340)]),
        ([(20, 1, 340), (60, 20, 300)], [("power", 60, 80, 300)]),
        ([(20, 1, 700), (60, 5, 230)], [("power", 20, 21, 700)]),
        ([(20, 6, 210)], []),
        ([(20, 0.2, 900)], []),
        ([(5, 90, 340)], []),
    ],
    ids=["one", "the longer", "the harder", "hardly harder", "a push", "all of it"],
)
def test_the_effort_that_stood_out_the_most_has_any_length(parts, found):
    assert pushed(*parts) == [(*part, pytest.approx(mean, rel=0.02)) for *part, mean in found]


def test_a_heart_tells_it_where_there_is_no_power():
    assert pushed((20, 10, 175), usual=125.0, column="hearts") == [
        ("heart", 20, 30, pytest.approx(175, rel=0.02))
    ]
