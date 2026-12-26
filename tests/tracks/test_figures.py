"""What a route map may say of a day in numbers, and what it keeps quiet about."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.tracks.figures import figures_of, together
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE


def walked(minutes, *, speed=3.0, start=0.0, every=5.0, north=0.0, heights=100.0, jitter=0.0):
    """A line that goes north at `speed` metres a second for so many minutes."""
    times = np.arange(0, minutes * 60 + 1, every)
    aside = np.random.default_rng(3).normal(0, jitter, (2, len(times)))
    return Line(
        times + start,
        LAT + (north + times * speed + aside[0]) / METRES_PER_DEGREE,
        LON + aside[1] / METRES_PER_DEGREE,
        np.broadcast_to(np.asarray(heights, float), times.shape).copy(),
    )


def test_a_steady_run_moves_all_the_time_it_takes():
    figures = figures_of([walked(60)], SportFamily.RUN)

    assert figures.metres == pytest.approx(10_800, rel=0.01)
    assert (figures.elapsed, figures.moving) == (3600, pytest.approx(3600, abs=30))
    assert figures.speed == pytest.approx(3.0, rel=0.02)
    assert figures.by_pace
    assert figures.climb == 0


def test_a_ride_is_told_by_its_speed():
    figures = figures_of([walked(60, speed=8)], SportFamily.RIDE)
    assert figures.speed == pytest.approx(8, rel=0.02)
    assert not figures.by_pace


@pytest.mark.parametrize("device", ["writes on", "stops writing", "writes jitter"])
def test_a_long_lunch_counts_as_time_but_not_as_moving(device):
    morning, afternoon = walked(60), walked(60, start=7200, north=10_800)
    noise = {"writes on": 0.0, "stops writing": 0.0, "writes jitter": 2.0}[device]
    lunch = walked(59, speed=0, start=3630, north=10_800, jitter=noise)
    lines = [morning, afternoon] if device == "stops writing" else [morning, lunch, afternoon]

    figures = figures_of([Line.joined(lines)], SportFamily.FOOT)

    assert figures.elapsed == 3 * 3600
    assert figures.moving == pytest.approx(7200, rel=0.03)


def test_the_noise_of_a_height_sensor_is_no_climbing():
    noise = np.random.default_rng(5).normal(0, 2.0, 721)
    hill = 100 + np.concatenate([np.linspace(0, 400, 361), np.linspace(400, 0, 360)])

    assert figures_of([walked(60, heights=100 + noise)], SportFamily.FOOT).climb == 0
    over = figures_of([walked(60, heights=hill + noise)], SportFamily.FOOT)
    assert over.climb == pytest.approx(400, rel=0.05)


def test_what_the_device_didnt_write_stays_unknown():
    heights = np.full(721, np.nan)
    heights[:300] = 100
    unknown = figures_of([walked(60, heights=heights)], SportFamily.FOOT)
    assert unknown.climb is None

    drawn = walked(60)
    without_clock = Line(np.arange(721.0) * 1e-3, drawn.latitudes, drawn.longitudes, heights)
    figures = figures_of([without_clock], SportFamily.RUN)
    assert (figures.elapsed, figures.moving, figures.speed) == (None,) * 3
    assert figures.metres == pytest.approx(10_800, rel=0.01)


def test_nothing_is_counted_between_two_pieces_but_the_time():
    pieces = [walked(60), walked(60, start=7200, north=50_000)]
    figures = figures_of(pieces, SportFamily.RIDE)
    assert figures.metres == pytest.approx(21_600, rel=0.01)
    assert (figures.elapsed, figures.moving) == (10_800, pytest.approx(7200, rel=0.02))


def test_days_add_up_and_one_unknown_height_leaves_the_total_unknown():
    day = figures_of([walked(60, speed=8)], SportFamily.RIDE)
    flat = figures_of([walked(60, speed=8, heights=np.nan)], SportFamily.RIDE)

    whole = together([day, day])
    assert whole.metres == pytest.approx(2 * day.metres)
    # Nights are no part of a journey's hours.
    assert (whole.elapsed, whole.moving) == (2 * day.elapsed, 2 * day.moving)
    assert whole.speed == pytest.approx(day.speed)
    assert whole.climb == 0
    assert together([day, flat]).climb is None
    assert together([day, flat]).metres == pytest.approx(2 * day.metres)


def test_a_figure_says_nothing_of_where():
    assert "lat" not in repr(figures_of([walked(10)], SportFamily.RUN))
