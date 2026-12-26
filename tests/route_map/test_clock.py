"""The marker's clock: the recording's own time, with its long stops shortened."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.clock import SHORTENED_SHARE, clock_of
from immich_memories.route_map.colours import PALETTE
from immich_memories.route_map.layout import Layout
from immich_memories.route_map.motion import Moments
from immich_memories.route_map.scene import Stop
from immich_memories.route_map.views import Journey
from immich_memories.tracks.line import Line
from tests.route_map.scenes import picture, scene
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE

FPS = 30
# Flat, then twice as slow uphill, an hour's lunch at the top, and down four times as fast.
FLAT, CLIMB, DOWN = (6000, 5.0), (3000, 2.5), (6000, 10.0)
LUNCH_S = 3600.0


def ride(lunch: float = LUNCH_S) -> Line:
    metres, times, heights = [np.zeros(1)], [np.zeros(1)], [np.full(1, 100.0)]
    for (length, speed), rise in ((FLAT, 0.0), (CLIMB, 0.08), (DOWN, -0.04)):
        steps = np.arange(10.0, length + 1, 10.0)
        if rise < 0 and lunch:
            wait = np.arange(10.0, lunch + 1, 10.0)
            metres.append(np.full_like(wait, metres[-1][-1]))
            heights.append(np.full_like(wait, heights[-1][-1]))
            times.append(times[-1][-1] + wait)
        heights.append(heights[-1][-1] + rise * steps)
        metres.append(metres[-1][-1] + steps)
        times.append(times[-1][-1] + steps / speed)
    along = np.concatenate(metres)
    return Line(
        np.concatenate(times),
        LAT + along / METRES_PER_DEGREE,
        np.full_like(along, LON),
        np.concatenate(heights),
    )


def journey(line: Line, metres: list[float], moments: Moments) -> Journey:
    shown = scene(lines=[line], shares=[at / line.metres for at in metres])
    stops = [Stop(picture(), at) for at in metres]
    made = type(shown).of(
        [line], stops, moments, look=shown.look, colour=shown.colour,
        words=shown.words, figures=shown.figures,
    )  # fmt: skip
    return Journey.of(made, Layout.of(480, 270, made.look), FPS)


def speeds(line: Line, metres: list[float], moments: Moments) -> dict[str, np.ndarray]:
    """Metres a second of film on each part of the ride, in whole frames of moving."""
    travelled = journey(line, metres, moments).travelled
    speed, at = np.diff(travelled) * FPS, travelled[:-1]
    ends = np.cumsum([0, FLAT[0], CLIMB[0], DOWN[0]])
    moving = np.convolve(speed > 1, np.ones(3), mode="same") == 3
    return {
        name: speed[moving & (at > low + 300) & (at < high - 300)]
        for name, low, high in zip(("flat", "climb", "down"), ends[:-1], ends[1:], strict=True)
    }


MOMENTS = Moments.of([6.0, 12.0], 15.0, 21.0)


def test_the_marker_is_slow_uphill_and_fast_downhill_as_it_was():
    found = speeds(ride(), [4000, 7500], MOMENTS)

    # One constant fraction of real time: before, between and after the pictures.
    fractions = {
        name: speed / real
        for (name, speed), (_, real) in zip(found.items(), (FLAT, CLIMB, DOWN), strict=True)
    }
    every = np.concatenate(list(fractions.values()))
    assert every.min() == pytest.approx(every.max(), rel=0.05)
    assert min(len(part) for part in fractions.values()) > 5


def test_a_long_stop_is_shortened_and_what_is_ridden_keeps_its_time():
    with_lunch, without = clock_of(ride()), clock_of(ride(lunch=0))

    ridden = without[-1]
    assert ridden == pytest.approx(1200 + 1200 + 600, rel=0.02)
    assert 0 < with_lunch[-1] - ridden <= 1.1 * SHORTENED_SHARE * ridden + 20


def test_a_short_stop_keeps_its_time():
    assert clock_of(ride(lunch=40))[-1] == pytest.approx(clock_of(ride(lunch=0))[-1] + 40, abs=25)


def test_a_line_without_times_goes_at_an_even_speed():
    order = replace(ride(lunch=0), times=np.arange(len(ride(lunch=0)), dtype=float) / 1000)

    found = speeds(order, [4000, 7500], MOMENTS)

    every = np.concatenate(list(found.values()))
    assert every.min() == pytest.approx(every.max(), rel=0.05)


def test_the_marker_waits_at_a_picture_and_is_there_when_it_comes_in():
    made = journey(ride(), [4000, 7500], MOMENTS)
    for at, enters in ((4000, 6.0), (7500, 12.0)):
        under = made.travelled[round(enters * FPS) : round((enters + 2) * FPS)]
        assert np.allclose(under, at, atol=1)


def test_no_line_is_orange():
    for red, green, blue in PALETTE:
        orange = red > 200 and 50 < green < 200 and blue < 100
        assert not orange, (red, green, blue)
