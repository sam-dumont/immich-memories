"""Pictures that belong to one column or strip move as one piece: the space between two of them is
the same in every frame, on every shape of film and for every seed."""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import combinations, pairwise

import pytest

from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.processing.group_carousel import carousel
from immich_memories.processing.group_grids import (
    CAROUSEL,
    MOSAIC,
    SQUARE,
    UPRIGHT,
    WIDE,
    Grid,
    grids,
)
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_scene import (
    GroupMoments,
    Pose,
    Scene,
    ScenePicture,
    full_screen,
    turned,
)

CANVASES = {UPRIGHT: (1080, 1920), WIDE: (1920, 1080), SQUARE: (1080, 1080)}
MOSAICS = [
    (frame, cells, grid)
    for frame in CANVASES
    for cells in (UPRIGHT, WIDE)
    for grid in grids(MOSAIC, frame, cells)
]
SEEDS = range(6)
BEAT = 0.6


def _moments(kind: str, count: int) -> GroupMoments:
    times = group_times(kind, count)
    assert times.leaves is not None
    return GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        times.leaves * BEAT,
        times.comfortable * BEAT,
        times.photo * BEAT,
    )


def _mosaic(frame: str, cells: str, grid: Grid, seed: int, tilt: float) -> Scene:
    rows = [ScenePicture(0.75 if cells == UPRIGHT else 4 / 3)] * grid.pictures
    photo = full_screen(0, "photo", rows[0], CANVASES[frame])
    look = {"seed": seed, "way": 1 if seed % 2 else -1, "tilt": tilt}
    return mosaic(CANVASES[frame], rows, _moments(MOSAIC, grid.pictures), look, photo, cells=cells)


def _arriving(scene: Scene) -> Iterator[dict[int, Pose]]:
    """The pictures in every frame until the photo comes forward."""
    for number in range(math.floor(scene.stands[1] * 30) + 1):
        yield {pose.index: pose for pose in scene.at(number / 30).poses}


def _upright(pose: Pose, tilt: float) -> tuple[float, float]:
    """The middle of a picture, seen without the lean of the whole."""
    return turned(pose.x, pose.y, -tilt)


@pytest.mark.parametrize("tilt", [-11.0, 6.0, 9.0])
@pytest.mark.parametrize(("frame", "cells", "grid"), MOSAICS)
def test_a_column_of_the_mosaic_comes_in_as_one_piece(frame, cells, grid, tilt):
    for seed in SEEDS:
        scene = _mosaic(frame, cells, grid, seed, tilt)
        rest = {pose.index: _upright(pose, tilt) for pose in scene.at(scene.stands[0]).poses}
        for shown in _arriving(scene):
            now = {index: _upright(pose, tilt) for index, pose in shown.items()}
            for a, b in combinations(shown, 2):
                if abs(rest[a][0] - rest[b][0]) < 1:
                    assert now[a][1] - now[b][1] == pytest.approx(rest[a][1] - rest[b][1])
            # None has a lean of its own, and none lies over another one.
            assert {pose.angle for pose in shown.values()} <= {tilt}
            for a, b in combinations(shown, 2):
                across, down = (abs(now[a][n] - now[b][n]) for n in (0, 1))
                assert across >= shown[a].width or down >= shown[a].height


@pytest.mark.parametrize("tilt", [-11.0, 9.0])
def test_the_columns_of_the_mosaic_still_come_from_opposite_sides(tilt):
    for seed in SEEDS:
        scene = _mosaic(UPRIGHT, UPRIGHT, Grid(3, 3), seed, tilt)
        rest = {pose.index: _upright(pose, tilt) for pose in scene.at(scene.stands[0]).poses}
        first = next(_arriving(scene))
        came = {round(rest[n][0]): _upright(p, tilt)[1] - rest[n][1] for n, p in first.items()}
        for left, right in pairwise(sorted(came)):
            assert came[left] * came[right] < 0


@pytest.mark.parametrize("frame", CANVASES)
def test_the_cards_of_the_carousel_keep_their_distance(frame):
    """Cards get a little smaller towards the edges, and nothing else changes what is between
    two of them."""
    shapes = (0.75, 4 / 3, 0.75, 1.0, 4 / 3, 0.66)
    rows = [ScenePicture(shape, key=f"p{n}") for n, shape in enumerate(shapes)]
    for seed in SEEDS:
        photo = full_screen(0, "p0", rows[0], CANVASES[frame])
        look = {"seed": seed, "way": 1, "tilt": 4.0}
        scene = carousel(CANVASES[frame], rows, _moments(CAROUSEL, len(rows)), look, photo)
        gaps: dict[tuple[int, int], list[float]] = {}
        for shown in _arriving(scene):
            for a, b in pairwise(sorted(shown.values(), key=lambda pose: pose.x)):
                gap = (b.x - b.width / 2) - (a.x + a.width / 2)
                gaps.setdefault((a.index, b.index), []).append(gap)
        assert len(gaps) == len(rows) - 1
        assert all(max(seen) < 1.5 * min(seen) for seen in gaps.values())
