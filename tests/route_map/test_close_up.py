"""The ground close to a camera is finer than the rest, and nobody can tell where that ends."""

from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from immich_memories.route_map.close_up import BLOCK, CloseUp, blocks_for
from immich_memories.route_map.country import mapped_country, on_plain_paper
from immich_memories.route_map.journey import Moment, Ride
from immich_memories.route_map.painter import Painter, Said
from immich_memories.route_map.plane import Grid
from immich_memories.route_map.satellite import between_the_cells
from immich_memories.route_map.terrain import PLAINS, ClosePictures, Surface, Terrain, Tone
from immich_memories.route_map.view import Pose, Tilted
from immich_memories.titles.map_look import BLUE
from tests.route_map.scenes import course
from tests.route_map.test_route_ground import COURSE, PLANE
from tests.route_map.test_sources import World, _store

GRID = Grid(-2_000.0, -2_000.0, 8.0, 500, 500)


def _seen(x, y, covers):
    return np.array([x], float), np.array([y], float), np.array([covers], float)


def test_blocks_are_as_fine_as_a_pixel_needs_and_no_finer():
    near, further, far = _seen(0, 0, 1.0), _seen(900, 0, 4.0), _seen(-1_500, 0, 9.0)

    blocks = blocks_for(GRID, [near, further, far], 0.8, 10**9)

    def at(x):
        return blocks.halved[int(2_000 / 8 / BLOCK), int((x + 2_000) / 8 / BLOCK)]

    assert (at(0), at(900), at(-1_500)) == (3, 1, 0)
    # The picture knows nothing smaller than this.
    assert blocks_for(GRID, [near], 3.5, 10**9).halved.max() == 1


def test_there_are_no_more_cells_than_allowed_and_all_of_a_way_gets_some():
    way = [_seen(x, 0, 1.0) for x in range(-1_800, 1_800, 50)]

    blocks = blocks_for(GRID, way, 0.8, 1_500_000)

    along = blocks.halved[int(2_000 / 8 / BLOCK), 1:-1]
    assert (4.0 ** blocks.halved[blocks.halved > 0]).sum() * BLOCK**2 <= 1_500_000
    assert along.min() == along.max() > 0


def _picture(grid):
    """A country with a path a few metres wide, straight down through the middle."""
    x = np.broadcast_to(grid.x(), (grid.rows, grid.columns))
    return np.where(np.abs(x - 60) < 2, 220, 110).astype(np.uint8)


def _painted(blocks, printed=None):
    shape = (GRID.rows, GRID.columns)
    chance = np.random.default_rng(2)
    rough = cv2.GaussianBlur(chance.random(shape).astype(np.float32), (0, 0), 12)
    heights = cv2.normalize(rough, None, 0, 60, cv2.NORM_MINMAX)
    close = blocks and ClosePictures(
        blocks, [(part, _picture(blocks.grid_of(part))) for part in blocks.parts()]
    )
    wide = cv2.resize(_picture(replace(GRID, cell=1.0, columns=4_000, rows=4_000)), shape[::-1],
                      interpolation=cv2.INTER_AREA)  # fmt: skip
    surface = Surface(
        heights,
        np.full(shape, 30, np.uint8),
        np.full((*shape, 3), 110, np.uint8),
        wide,
        close,
    )
    return Terrain.painted(GRID, surface, PLAINS, Tone(0.0, 60.0), printed)


def _colours(close, halved, x, y):
    """At places given in metres."""
    across, down = (x - GRID.x0) / GRID.cell, (y - GRID.y0) / GRID.cell
    at = [np.asarray(each, np.float32) for each in (across, down)]
    return close.colours(halved, *at, close.block_at(*at))


@pytest.fixture(scope="module")
def blocks():
    return blocks_for(GRID, [_seen(0, 0, 1.0)], 0.8, 10**9)


def test_a_path_shows_from_close_by_and_the_block_ends_nowhere(blocks):
    fine, plain = _painted(blocks), _painted(None)
    assert isinstance(fine.close, CloseUp)
    x = np.arange(-400, 400, 1.0, np.float32)
    row = np.full((1, len(x)), 10.0, np.float32)

    def across(halved):
        return _colours(fine.close, halved, x[None], row)[0]

    inside = blocks.halved[blocks.halved.shape[0] // 2] > 0
    left = GRID.x0 + np.flatnonzero(inside)[0] * BLOCK * GRID.cell
    right = GRID.x0 + (np.flatnonzero(inside)[-1] + 1) * BLOCK * GRID.cell
    here = (x > left + 1) & (x < right - 1)
    map_ = cv2.remap(
        plain.copies[0].astype(np.float32),
        (x[None] - GRID.x0) / 8 - 0.5,
        (row - GRID.y0) / 8 - 0.5,
        cv2.INTER_LINEAR,
    )[0]
    light = across(3).astype(float).mean(axis=1)
    path, beside = np.abs(x - 60) < 1.5, here & (np.abs(x - 60) > 12) & (np.abs(x - 60) < 40)
    assert light[path].mean() > light[beside].mean() + 12
    # In the map's own cells it is as wide as a cell is.
    edge = (np.abs(x - 60) > 4) & (np.abs(x - 60) < 7)
    assert light[path].mean() - light[edge].mean() > 2 * (map_[path].mean() - map_[edge].mean())
    # Everywhere else, up to the last cell of the block, it is the map.
    same = here & (np.abs(x - 60) > 40)
    assert same.sum() > 100
    assert np.abs(across(3)[same].astype(float) - map_[same]).max() < 4
    assert np.abs(across(1)[same].astype(float) - map_[same]).max() < 4


def test_a_camera_over_the_blocks_sees_the_path(blocks):
    pose = Pose(60.0, 0.0, 0.0, 900.0, 25.0, 0.0, 900.0, 320.0, 180.0, 640, 360)

    def contrast_of(terrain):
        line = Tilted(terrain, pose).ground()[180].astype(float).mean(axis=1)
        return line[318:323].max() - np.median(line[280:360])

    assert contrast_of(_painted(blocks)) > 1.6 * contrast_of(_painted(None)) > 0


def test_streets_are_printed_on_the_close_ground_too(blocks):
    def printed(picture, grid, water):
        assert water.shape == picture.shape[:2]
        picture[:, np.abs(grid.x() - 100) < 6] = (10, 10, 10)

    fine = _painted(blocks, printed)
    x, y = np.full((1, 1), 100, np.float32), np.zeros((1, 1), np.float32)

    assert _colours(fine.close, 3, x, y).max() < 14


def _seen_from_above(leans: float) -> tuple[np.ndarray, np.ndarray]:
    """Fields without any order, and how far to the right of a line each cell lies. The line runs
    from north to south, and leans by so many cells for each."""
    fine = np.random.default_rng(4).normal(100, 6, (1_024, 1_024))
    down, across = np.indices(fine.shape)
    return fine, across - 500 - leans * (down - 512)


def _across_the_line(fine: np.ndarray, aside: np.ndarray, turned: bool = False) -> np.ndarray:
    """How light the ground is on the way over the line, cell by cell from 60 before it to 60 past
    it, all along it."""
    fine = np.clip(fine, 1, 255).astype(np.uint8)
    fine = np.ascontiguousarray(fine.T if turned else fine)
    light = between_the_cells(fine, np.ones(fine.shape, np.float32), 1.0, 8)
    light = (light.T if turned else light)[200:800]
    beside = np.round(aside).astype(int)[200:800]
    return np.array([light[beside == at].mean() for at in range(-60, 60)])


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("leans", [0.0, 0.01, -0.03])
def test_where_two_pieces_of_the_picture_meet_no_line_shows(turned, leans):
    fine, aside = _seen_from_above(leans)
    fine[aside >= 0] += 60

    along = np.abs(_across_the_line(fine, aside, turned))

    assert along[50:70].max() < along[:40].max() + 0.05


@pytest.mark.parametrize("wide", [6, 14])
@pytest.mark.parametrize("leans", [0.0, 0.03, 0.3])
def test_a_road_or_a_canal_stays_on_the_picture(leans, wide):
    fine, aside = _seen_from_above(leans)
    fine[(aside >= 0) & (aside < wide)] -= 50

    along = _across_the_line(fine, aside)

    assert along[61 : 59 + wide].mean() < along[:50].mean() - 0.05


def test_the_edge_of_a_wood_that_runs_askew_stays_on_the_picture():
    """Only what runs as the pieces of the picture do is taken for one of them."""
    fine, aside = _seen_from_above(0.3)
    fine[aside >= 0] -= 50

    along = _across_the_line(fine, aside)

    assert along[56:59].mean() - along[61:64].mean() > 0.2


def _country(tmp_path, monkeypatch, world, **more):
    # WHY: the hosts are other people's; the store is the app's own around them.
    monkeypatch.setattr(
        "immich_memories.route_map.country.GroundStore", lambda where: _store(where, world, **more)
    )
    moment = Moment(0.0, COURSE.length, 11.0, follows=True)
    return mapped_country(
        PLANE, COURSE,
        lambda style, height_at: Ride(COURSE, moment, style, (640, 360), 30, height_at),
        tmp_path, BLUE,
    )  # fmt: skip


def test_without_its_finest_picture_a_map_keeps_its_ground(tmp_path, monkeypatch):
    world = World()
    found = _country(tmp_path / "whole", monkeypatch, world)
    assert found is not None and found.terrain.close is not None
    finest = max(url.split("/tile/")[1].split("/")[0] for url in world.asked if "/tile/" in url)

    without = _country(tmp_path / "less", monkeypatch, World(fails=(f"/tile/{finest}/",)))

    assert without is not None and without.terrain.close is None
    assert without.credit == found.credit


def test_a_camera_that_stands_still_has_its_ground_drawn_once(monkeypatch):
    drawn = []
    ground = Tilted.ground
    monkeypatch.setattr(Tilted, "ground", lambda self: drawn.append(1) or ground(self))
    on = course(12)
    moment = Moment(0.0, on.length, 11.0)
    country = on_plain_paper(
        on, lambda style, height_at: Ride(on, moment, style, (640, 360), 30, height_at), BLUE
    )
    painter = Painter(country.ride, country.terrain, Said((), None))

    first, last = painter.frame(0), painter.frame(200)

    assert len(drawn) == 1
    assert (first != last).any()
