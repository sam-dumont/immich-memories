"""Stretches: long enough, on the road and along it, and none where nobody can be sure."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from immich_memories.route_map.roads import Road
from immich_memories.route_map.stretches import Surfaces
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily
from tests.tracks.synthetic import LAT, LON, METRES_PER_DEGREE

EAST = METRES_PER_DEGREE * math.cos(math.radians(LAT))


def way(*, shaking=0.0, hole=None) -> Line:
    """Twenty kilometres due north at 2 m/s."""
    metres = np.arange(0, 20_000, 7.0)
    aside = np.random.default_rng(2).normal(0, shaking, (2, len(metres)))
    line = Line(
        np.arange(len(metres)) * 3.5,
        LAT + (metres + aside[0]) / METRES_PER_DEGREE,
        LON + aside[1] / EAST,
        np.full(len(metres), 50.0),
    )
    return line.part((line.times < hole[0]) | (line.times > hole[1])) if hole else line


def road(starts, ends, *, aside=0.0, surface="sett") -> Road:
    along = np.array([starts, (starts + ends) / 2, ends], float)
    return Road(surface, LAT + along / METRES_PER_DEGREE, np.full(3, LON + aside / EAST))


def shown(*roads, lines=None, between=(), sport=SportFamily.RIDE):
    return Surfaces.under(lines or [way()], sport, roads).worth_telling(*between)


def spans(*roads, lines=None):
    """In metres along a way of 2 m/s."""
    [surfaced] = shown(*roads, lines=lines)
    return [(round(2 * a, -2), round(2 * b, -2)) for a, b in surfaced.stretches]


def test_a_stretch_along_a_rare_surface_is_worth_telling_with_its_share():
    [surfaced] = shown(road(5_000, 9_000))

    assert surfaced.word == "cobbles"
    [stretch] = surfaced.stretches
    assert stretch == pytest.approx((2_500, 4_500), abs=12)
    assert surfaced.share == pytest.approx(0.2, abs=0.01)


@pytest.mark.parametrize(
    "other",
    [
        road(5_000, 5_200),
        # Long enough, and over too soon to say anything.
        road(5_000, 6_000),
        # The next street, and one that is only crossed.
        road(5_000, 9_000, aside=25),
        Road("sett", np.full(2, LAT + 0.05), np.array([LON - 0.01, LON + 0.01])),
    ],
)
def test_a_short_one_a_neighbour_and_a_crossing_are_not(other):
    assert shown(other) == []


def test_a_corner_of_tarmac_does_not_end_it_and_a_kilometre_does():
    assert spans(road(5_000, 7_000), road(7_050, 9_000)) == [(5_000, 9_000)]
    assert len(spans(road(5_000, 7_000), road(8_000, 10_000))) == 2


def test_kinds_that_share_a_word_are_one_thing_and_their_time_counts_together():
    kinds = road(2_000, 5_000, surface="compacted"), road(5_000, 5_800, surface="fine_gravel")

    assert [shown(kind) for kind in kinds] == [[], []]
    assert spans(*kinds) == [(2_000, 5_800)]
    # Other words are something else.
    assert spans(*kinds, road(9_000, 9_500)) == [(2_000, 5_800)]


def test_the_most_worth_telling_comes_first():
    roads = road(1_000, 9_000, surface="sand"), road(10_000, 19_000)
    assert [surfaced.word for surfaced in shown(*roads)] == ["cobbles", "sand"]


def test_a_part_of_the_way_has_only_its_own():
    everywhere = road(2_000, 6_000), road(12_000, 18_000)

    [first] = shown(*everywhere, between=(500, 4_000))
    [stretch] = first.stretches
    assert stretch == pytest.approx((1_000, 3_000), abs=12)
    # Still a share of the whole way.
    assert first.share == pytest.approx(0.2, abs=0.01)
    assert shown(*everywhere, between=(3_100, 5_900)) == []


def test_positions_a_little_off_the_road_still_find_it():
    [surfaced] = shown(road(5_000, 9_000), lines=[way(shaking=2.0)])
    assert surfaced.share == pytest.approx(0.2, abs=0.02)


def test_a_part_that_was_not_recorded_is_left_out():
    assert shown(road(5_000, 9_000), lines=[way(hole=(3_000, 3_600))]) == []


def test_standing_on_it_does_not_count_and_a_stop_on_the_way_changes_nothing():
    line = way()
    # Three quarters of an hour at the side of the road, 5.5 km on.
    stopped = replace(line, times=line.times + 2_700 * (line.times > 2_750))
    short, long = road(5_000, 6_000), road(5_000, 9_000)

    assert shown(short, lines=[stopped]) == []
    [[there], [without]] = shown(long, lines=[stopped]), shown(long, lines=[line])
    assert there.score == pytest.approx(without.score, rel=0.01)
    # On foot nobody can tell a stop from a slow climb: all of it counts.
    assert shown(short, lines=[stopped], sport=SportFamily.FOOT)


def test_every_piece_of_the_way_counts_and_a_way_without_roads_has_nothing():
    line = way()
    pieces = [line.part(slice(0, 1_000)), line.part(slice(1_100, None))]

    assert spans(road(10_000, 14_000), lines=pieces) == [(10_000, 14_000)]
    assert shown() == []
