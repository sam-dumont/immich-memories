"""The edge of a hill in a tilted view: smooth along itself, and as even as the camera moves."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.route_map.sight import meets
from immich_memories.route_map.terrain import Terrain
from immich_memories.route_map.view import Pose, Tilted, in_sight, up_to_the_hills
from tests.route_map.scenes import a_pose, a_ridge


def _edge(terrain: Terrain, pose: Pose) -> np.ndarray:
    """How far down the hill begins, in pixels, for each column: the black above it."""
    frame = Tilted(terrain, pose).ground()[..., 0].astype(float) / 255
    # Up to the middle of the hill's front; what lies before its foot is white too.
    return (1 - frame).sum(axis=0)


def _uneven(edge: np.ndarray) -> float:
    """How far it usually is from a smooth curve, in pixels."""
    at = np.linspace(-1, 1, len(edge))
    return float(np.std(edge - np.polyval(np.polyfit(at, edge, 4), at)))


@pytest.mark.parametrize("leans", [0.004, 0.03, 0.09])
def test_a_ridge_is_a_smooth_line_and_no_staircase(leans):
    assert _uneven(_edge(a_ridge(leans), a_pose())[40:440]) < 0.12


@pytest.mark.parametrize(
    "moves",
    [
        lambda much: {"distance": 2_000.0 - 60 * much},
        lambda much: {"x": 40 * much, "heading": 3 * much},
        lambda much: {"pitch": 20 + 0.8 * much},
    ],
    ids=["closer", "past it", "looking up"],
)
def test_an_edge_moves_as_evenly_as_the_camera(moves):
    terrain = a_ridge(0.02)
    way = np.array([_edge(terrain, a_pose(**moves(much)))[60:420:24]
                    for much in np.linspace(0, 1, 41)])  # fmt: skip

    assert max(_uneven(column) for column in way.T) < 0.12


def test_what_the_frame_does_not_show_is_not_drawn_and_nothing_else_changes(monkeypatch):
    """Below a camera that looks down the directions spread out, and most of them are off the
    frame further away."""
    terrain, pose = a_ridge(0.02), a_pose(pitch=64.0, distance=1_200.0, width=960, height=540)
    drawn = Tilted(terrain, pose).ground()
    asked = []

    def everything(*args):
        some = in_sight(*args)
        asked.append(some.mean())
        return np.ones_like(some)

    monkeypatch.setattr("immich_memories.route_map.view.in_sight", everything)

    np.testing.assert_array_equal(drawn, Tilted(terrain, pose).ground())
    assert asked and asked[0] < 0.8


@pytest.mark.parametrize("pitch", [25.0, 45.0, 64.0])
def test_a_camera_that_looks_down_looks_no_further_than_its_highest_row(pitch):
    """Wherever the ground is lowest, that row has met it by then: nothing on the frame is sky."""
    terrain = a_ridge(0.0)
    level, down = (Tilted(terrain, a_pose(pitch=at))._sight for at in (4.0, pitch))

    met = meets(down, terrain.heights, terrain.grid, slice(0, down.columns))

    assert down.steps[-1] < level.steps[-1] / 2
    assert met.away.max() < down.steps[-1]


def test_every_part_a_pixel_reads_is_in_sight():
    # Four corners of one patch that reaches over three parts, and reads one cell further.
    rows, columns = np.array([[10.0, 10.0], [29.5, 29.5]]), np.array([[8.0, 35.0], [8.0, 35.0]])

    seen = in_sight(rows, columns, (6, 6), (10, 10))

    assert seen[0:4, 0:4].all()
    assert not seen[4:].any() and not seen[:, 4:].any()


def test_a_line_goes_behind_a_hill_right_at_its_edge():
    """Wherever its points happen to lie: they are three pixels apart."""
    terrain, pose = a_ridge(0.02), a_pose()
    view = Tilted(terrain, pose)
    ends = []
    for first in np.linspace(900, 920, 9):
        # From in front of the ridge over its crest, and down the back.
        y = np.arange(first, -2_600, -9.0)
        x = np.full(len(y), 60.0)
        z = terrain.height_at(x, y) + 8
        at, _ = view.place(x, y, z)
        line, wide, seen = up_to_the_hills(at, np.full(len(y), 5.0), view.clear(x, y, z))
        assert len(line) == len(wide) == len(seen) > len(y)
        ends.append(line[np.flatnonzero(~seen)[0] - 1])
    ends = np.array(ends)

    assert np.ptp(ends[:, 1]) < 0.5
    edge = _edge(terrain, pose)[int(ends[0][0])]
    # The line lies a little above the ground.
    assert edge - 4 < ends[:, 1].mean() < edge + 1


def test_one_point_in_the_shade_of_a_crest_is_no_hill():
    at = np.stack([np.arange(6.0), np.zeros(6)], axis=1)

    _, _, seen = up_to_the_hills(at, np.ones(6), np.array([3.0, 2.0, -1.0, 2.0, 3.0, 3.0]))

    assert seen.all() and len(seen) == 6
