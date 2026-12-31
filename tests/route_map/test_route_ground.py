"""The country of a recorded route, from open map data: what it shows, and what it does without."""

from __future__ import annotations

import pytest

from immich_memories.processing.memory_budget import MemoryBudget
from immich_memories.route_map.country import _most_cells, closest_look, mapped_country
from immich_memories.route_map.course import Course
from immich_memories.route_map.journey import Moment, Ride
from immich_memories.route_map.plane import FINE_CELL_M, Plane
from immich_memories.titles.map_look import BLUE
from tests.route_map.scenes import course, winding
from tests.route_map.test_sources import World, _store

LINE = winding(12)
PLANE = Plane.around([LINE])
COURSE = Course.of([LINE], PLANE)


@pytest.fixture
def country(tmp_path, monkeypatch):
    """The real country of a ride, from these hosts."""

    def make(world, *, folder=tmp_path, **more):
        # WHY: the three hosts are other people's; the store is the app's own around them.
        monkeypatch.setattr(
            "immich_memories.route_map.country.GroundStore",
            lambda where: _store(where, world, **more),
        )
        moment = Moment(0.0, COURSE.length, 11.0)
        return mapped_country(
            PLANE, COURSE,
            lambda style, height_at: Ride(COURSE, moment, style, (640, 360), 30, height_at),
            folder, BLUE,
        )  # fmt: skip

    return make


def test_the_country_is_painted_from_what_the_hosts_say(country):
    found = country(World())

    assert found is not None
    assert "ESA WorldCover" in found.credit
    assert found.terrain.height_at(0.0, 0.0) == pytest.approx(
        400 * found.terrain.style.taller, rel=0.02
    )


def test_only_whole_tiles_are_asked_for_and_never_a_position(country):
    world = World()
    country(world)

    places = {f"{value:.3f}" for value in (*LINE.latitudes, *LINE.longitudes)}
    assert not [url for url in world.asked if any(place in url for place in places)]
    assert len(set(world.asked)) < 200


@pytest.mark.parametrize("host", ["terrarium", "_Map.tif", "S2RGBNIR"])
def test_a_host_that_does_not_answer_leaves_no_ground(country, host, caplog):
    assert country(World(fails=(host,))) is None
    assert "can't be had" in caplog.text
    # No address: it would name the area.
    assert "http" not in caplog.text


def test_an_area_without_any_land_file_is_not_painted_as_water(country, caplog):
    assert country(World(lacks=("_Map.tif",))) is None
    assert "can't be had" in caplog.text


def test_from_close_by_the_ground_has_as_many_cells_across_the_frame(tmp_path, monkeypatch):
    # WHY: the three hosts are other people's; the store is the app's own around them.
    monkeypatch.setattr(
        "immich_memories.route_map.country.GroundStore", lambda where: _store(where, World())
    )
    closest = closest_look(PLANE)

    def seen(km, *near):
        on = course(km)
        moment = Moment(0.0, on.length, 11.0, tilted=False)
        found = mapped_country(
            PLANE, on,
            lambda style, height_at: Ride(on, moment, style, (1920, 1080), 30, height_at, *near),
            tmp_path, BLUE,
        )  # fmt: skip
        assert found is not None
        return found.ride.narrowest, found.terrain.grid.cell

    usual, cell = seen(0.3)
    near, finer = seen(0.3, closest)

    assert cell == FINE_CELL_M
    assert closest <= near < usual
    assert near / finer == pytest.approx(usual / cell, rel=0.01)


def test_a_small_container_gets_a_coarser_ground():
    small = MemoryBudget(1024**3, "container limit")
    large = MemoryBudget(64 * 1024**3, "physical RAM")

    assert _most_cells(small) * 25 <= small.size / 4
    assert _most_cells(None) < _most_cells(small) < _most_cells(large)
