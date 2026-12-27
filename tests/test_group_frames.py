"""The frames of a group, drawn: no black, no white, no face lost, nothing drawn twice."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.group_frames import GroupPainter, blurred_canvas, group_frames
from immich_memories.processing.group_grids import MOSAIC, WALL
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_scene import (
    Crop,
    GroupMoments,
    Moment,
    Pose,
    ScenePicture,
    full_screen,
)
from immich_memories.processing.group_wall import wall

CANVAS = (360, 640)
SHAPES = (3 / 4, 4 / 3, 3 / 4, 16 / 9, 4 / 3, 1.0, 3 / 4, 4 / 3, 3 / 4)
MOMENTS = {
    WALL: GroupMoments((1.2, 1.8, 2.4, 3.0), None, 6.6),
    MOSAIC: GroupMoments((0.6, 1.2, 1.8), 6.0, 7.8),
}


def _colours(depth: type) -> list[tuple[int, int, int]]:
    scale = 257 if depth is np.uint16 else 1
    rng = np.random.default_rng(3)
    return [tuple(int(v) * scale for v in rng.integers(60, 200, 3)) for _ in SHAPES]


def _drawn(kind: str, depth: type = np.uint8, seed: int = 3):
    colours = _colours(depth)
    pictures = [
        np.full((300, round(300 * shape), 3), colour, depth)
        for shape, colour in zip(SHAPES, colours, strict=True)
    ]
    rows = [ScenePicture(shape) for shape in SHAPES]
    photo = full_screen(0, "photo", rows[0], CANVAS)
    look = {"seed": seed, "way": 1, "tilt": 7}
    scene = (wall if kind == WALL else mosaic)(CANVAS, rows, MOMENTS[kind], look, photo)
    return (
        scene,
        GroupPainter(CANVAS, pictures, blurred_canvas(pictures[0], CANVAS)),
        colours,
    )


@pytest.mark.parametrize("depth", [np.uint8, np.uint16])
@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_each_picture_is_drawn_in_its_place_in_its_own_colour(kind, depth):
    scene, painter, colours = _drawn(kind, depth)
    frame = painter.frame(scene.at(4.5))

    assert (frame.shape, frame.dtype) == ((640, 360, 3), depth)
    for place, colour in zip(scene.places, colours, strict=True):
        x, y = min(359, max(0, int(place.x))), int(place.y)
        assert np.abs(frame[y, x].astype(int) - colour).max() <= 1


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_no_frame_has_black_or_white_of_its_own(kind):
    """The pictures are all mid-toned, so whatever is darker or lighter was added."""
    scene, painter, _ = _drawn(kind)
    for t in np.arange(0, 7.8, 0.4):
        frame = painter.frame(scene.at(float(t)))
        assert frame.max() <= 235
        assert frame.min() >= 60 * 0.6


def test_the_wall_opens_and_the_mosaic_ends_exactly_on_the_photo():
    for kind, t in ((WALL, 0.0), (MOSAIC, 7.7)):
        scene, painter, colours = _drawn(kind)
        frame = painter.frame(scene.at(t))
        assert np.abs(frame[20:-20, 5:-5].astype(int) - colours[0]).max() <= 1


def test_a_frame_in_which_nothing_moves_is_drawn_once(monkeypatch):
    scene, painter, _ = _drawn(MOSAIC)
    drawn = []
    real = painter.frame
    monkeypatch.setattr(painter, "frame", lambda moment: drawn.append(moment) or real(moment))
    frames = list(group_frames(painter, scene, 30, 234))

    assert len(frames) == 234
    start, end = scene.stands
    assert len(drawn) <= 234 - (end - start) * 30 + 2


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_the_same_seed_draws_the_same_frames_and_another_one_visibly_others(kind):
    def frames(seed: int) -> np.ndarray:
        scene, painter, _ = _drawn(kind, seed=seed)
        return np.stack([painter.frame(scene.at(t)) for t in (1.0, 1.9, 2.6, 4.5)]).astype(int)

    first = frames(3)
    assert (frames(3) == first).all()
    for seed in (4, 5, 6):
        assert np.abs(frames(seed) - first).mean() > 5


def test_a_dark_photo_gives_a_light_background_but_not_in_hdr():
    dark = np.full((300, 200, 3), (30, 20, 18), np.uint8)
    assert blurred_canvas(dark, CANVAS).mean() > 120
    assert abs(blurred_canvas(dark, CANVAS, lighter=False).mean() - dark.mean()) < 1


def test_a_picture_with_detail_does_not_shimmer_when_small():
    """Fine lines shown at a fifth of their size are averaged, not picked."""
    lines = np.zeros((1200, 900, 3), np.uint8)
    lines[::2] = 200
    pose = Pose(0, 180.3, 320.4, 120, 160, 7, 1, Crop())
    background = np.full((640, 360, 3), 90, np.uint8)
    frame = GroupPainter(CANVAS, [lines], background).frame(Moment((pose,)))
    assert frame[290:350, 150:210].std() < 12
