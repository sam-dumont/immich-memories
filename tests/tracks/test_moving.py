"""How long an outing was on the move, and when nobody can say."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.tracks.line import Line
from immich_memories.tracks.moving import moving_clock, moving_seconds
from immich_memories.tracks.rules import SportFamily
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE

RIDE, RUN, FOOT = SportFamily.RIDE, SportFamily.RUN, SportFamily.FOOT


def recorded(*parts, every=1.0, shaking=0.0, height=100.0) -> Line:
    """A line due north: (minutes, metres a second) one after the other."""
    speeds = np.concatenate([np.full(int(minutes * 60), float(speed)) for minutes, speed in parts])
    metres = np.concatenate(([0.0], np.cumsum(speeds)))
    at = np.arange(0, len(metres), int(every))
    aside = np.random.default_rng(3).normal(0, shaking, (2, len(at)))
    return Line(
        at.astype(float),
        LAT + (metres[at] + aside[0]) / METRES_PER_DEGREE,
        LON + aside[1] / METRES_PER_DEGREE,
        np.full(len(at), height),
    )


def without(line: Line, starts: float, ends: float) -> Line:
    """The line with nothing recorded between these two seconds."""
    return line.part((line.times < starts) | (line.times > ends))


STOPPED = recorded((60, 8), (20, 0), (60, 8))


def test_the_devices_own_timer_goes_first():
    assert moving_seconds(STOPPED, RIDE, 7_230) == 7_230


@pytest.mark.parametrize("sport", [RIDE, RUN])
def test_without_a_timer_the_positions_say_when_somebody_moved(sport):
    assert moving_seconds(STOPPED, sport) == pytest.approx(7_200, rel=0.02)


@pytest.mark.parametrize("timer", [3_000, 9_500])
def test_a_timer_that_doesnt_fit_the_line_isnt_used(timer):
    assert moving_seconds(STOPPED, RIDE, timer) == pytest.approx(7_200, rel=0.02)


def test_nobody_says_how_long_a_walk_moved():
    assert moving_seconds(recorded((120, 1.2)), FOOT, 7_000) is None


@pytest.mark.parametrize("sport", [RIDE, RUN])
@pytest.mark.parametrize("minutes", [12, 25, 45])
def test_a_short_outing_has_a_time_as_good_as_a_long_one(sport, minutes):
    outing = recorded((minutes, 4), (3, 0), (minutes, 4), shaking=1.0)

    assert moving_seconds(outing, sport) == pytest.approx(2 * minutes * 60, abs=30)


def test_an_outing_that_got_nowhere_has_no_time_on_the_move():
    assert not moving_seconds(recorded((30, 0), shaking=1.0), RIDE)


def test_a_ride_with_a_hole_has_no_time_of_its_own():
    assert moving_seconds(without(recorded((120, 8)), 3_000, 3_600), RIDE) is None


def test_the_clock_stands_still_while_somebody_does():
    times, moved = moving_clock(STOPPED, RIDE)

    at = np.interp([3_600, 4_800, 8_400], times, moved)
    assert at == pytest.approx([3_600, 3_600, 7_200], abs=20)
    assert np.interp(4_800, *moving_clock(STOPPED, FOOT)) == pytest.approx(4_800)
