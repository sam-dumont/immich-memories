"""The shades of a way: the same in the line and in its graph, from this very outing."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.buckets import STEPS, Buckets
from immich_memories.route_map.series import Measured, Series
from immich_memories.route_map.totals import Ground
from immich_memories.titles.map_look import ON_PAPER, contrast
from immich_memories.tracks.rules import SportFamily
from tests.route_map.test_totals import rows, travelled


def _series(values) -> Series:
    values = np.asarray(values, float)
    return Series(Measured.SPEED, np.linspace(0, 10_000, len(values)), values, 1.0)


def _parts(steps) -> list[int]:
    edges = [0, *(np.flatnonzero(np.diff(steps)) + 1).tolist(), len(steps)]
    return [b - a for a, b in zip(edges, edges[1:], strict=False)]


@pytest.mark.parametrize("fast", [2.0, 12.0])
def test_every_shade_is_used_whatever_is_fast_for_others(fast):
    steps = Buckets.of(_series(fast * np.linspace(0.5, 1.5, 160))).steps

    assert np.bincount(steps).tolist() == [40] * STEPS
    assert (np.diff(steps) >= 0).all()


def test_no_part_is_a_speck():
    shaking = 10 + np.random.default_rng(3).normal(0, 1, 160)

    parts = _parts(Buckets.of(_series(shaking)).steps)

    assert len(parts) == 1 or min(parts) > 160 / 40


def test_the_shades_go_from_light_to_the_ink_of_the_line():
    shades = ON_PAPER.steps(STEPS)
    apart = [
        float(contrast(np.array(one), np.array([other], float))[0])
        for one, other in zip(shades, shades[1:], strict=False)
    ]

    assert shades[-1] == ON_PAPER.line
    assert sum(shades[0]) > sum(shades[-1])
    assert min(apart) > 1.3


def test_only_what_somebody_did_gives_the_way_its_shades():
    fast, slow = rows(travelled(SportFamily.RIDE, [20, 40]))[1].graph.buckets.at(
        np.array([70_000.0, 1_000.0])
    )
    assert fast > slow

    hill = travelled(SportFamily.FOOT, [3, 6], hours=5, hill=2_000, base=800)
    assert [row.graph.buckets for row in rows(hill) if row.graph] == [None, None]
    # A surface that is marked on the way has it to itself.
    marked = rows(travelled(SportFamily.RIDE, [20, 40]), grounds=[Ground("cobbles", 0.2, [])])
    assert [row.graph.buckets for row in marked if row.graph] == [None]
