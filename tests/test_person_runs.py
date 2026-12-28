"""The pictures one person can go through without leaving their place, and which photos are read."""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pytest

from immich_memories.analysis.structure.person_runs import (
    MOST_READ,
    Candidate,
    Posed,
    could_show_a_body,
    person_runs,
    reading_order,
)
from immich_memories.photos.body_outlines import Body

_WIDE = (1920.0, 1080.0)
_START = datetime(2025, 1, 6, 12)


def _posed(name: str, day: int, pose: str = "standing") -> Posed:
    outline = np.zeros((80, 112), bool)
    outline[:, slice(44, 68) if pose == "standing" else slice(20, 92)] = True
    body = Body(0.4, 0.15, 0.6, 0.85, False, np.packbits(outline).tobytes())
    return Posed(name, _START + timedelta(days=day), 0.75, body)


def _never(_one: str, _other: str) -> bool:
    return False


def _names(runs) -> list[list[str]]:
    return [[row.asset_id for row in run] for run in runs]


def test_a_run_is_the_same_pose_on_different_days_by_date():
    pictures = [_posed("c", 60), _posed("a", 0), _posed("sits", 30, "sitting"), _posed("b", 20)]
    assert _names(person_runs(pictures, _WIDE, _never)) == [["a", "b", "c"]]


def test_two_that_fit_are_no_run():
    assert person_runs([_posed("a", 0), _posed("b", 20)], _WIDE, _never) == []


def test_pictures_of_the_same_week_are_no_time_passing():
    assert person_runs([_posed(str(n), n) for n in range(5)], _WIDE, _never) == []


def test_a_copy_of_a_picture_is_not_shown_beside_it():
    pictures = [_posed("a", 0), _posed("b", 20), _posed("b again", 40)]
    assert person_runs(pictures, _WIDE, lambda one, other: {one, other} == {"b", "b again"}) == []


def test_a_long_run_stops_at_seven_and_the_rest_makes_another():
    runs = person_runs([_posed(str(n), 10 * n) for n in range(12)], _WIDE, _never)
    assert [len(run) for run in runs] == [7, 5]
    assert len({name for run in _names(runs) for name in run}) == 12


def _photo(day: int, face=(0.45, 0.2, 0.55, 0.3), name: str = "") -> Candidate:
    return Candidate(name or f"day {day}", _START + timedelta(days=day), 0.75, face)


@pytest.mark.parametrize(
    ("face", "could"),
    [
        pytest.param((0.45, 0.2, 0.55, 0.3), True, id="room for a body"),
        pytest.param((0.3, 0.2, 0.7, 0.6), False, id="a portrait"),
        pytest.param((0.49, 0.2, 0.51, 0.22), False, id="far away"),
        pytest.param((0.45, 0.7, 0.55, 0.8), False, id="at the bottom"),
    ],
)
def test_only_a_photo_with_room_for_a_body_is_read(face, could):
    assert could_show_a_body(face) is could


def test_the_photos_read_are_spread_over_the_whole_period_the_best_of_each_week_first():
    first_week = [_photo(0, (0.45, 0.4, 0.55, 0.5), "low"), _photo(1, name="high")]
    later = [_photo(7 * week) for week in range(1, 4)]
    order = [row.asset_id for row in reading_order([*first_week, *later])]
    assert order[0] == "high" and order[-1] == "low"


def test_no_film_reads_more_than_its_share():
    many = [_photo(day // 4, name=str(day)) for day in range(1400)]
    order = reading_order(many)
    assert len(order) == MOST_READ
    assert max(row.taken for row in order) - min(row.taken for row in order) > timedelta(days=330)
