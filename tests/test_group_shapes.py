"""Groups on a wide and on a square film: no bare corner, no face cut, every picture there, places
that suit the pictures, and an upright film that is none the wiser."""

from __future__ import annotations

import random
from dataclasses import replace
from itertools import combinations, pairwise

import cv2
import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_choice import layouts
from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.generate_groups import _LAYOUTS as MAKES
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CELLS,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    SQUARE,
    STILLS,
    UPRIGHT,
    WALL,
    WIDE,
    most_shown,
)
from immich_memories.processing.group_scene import (
    FacesCut,
    GroupMoments,
    Pose,
    Scene,
    ScenePicture,
    full_screen,
    main_faces,
    turned,
)
from tests.test_many_pictures import _film, _planned

CANVASES = {WIDE: (1920.0, 1080.0), SQUARE: (1080.0, 1080.0)}
BEAT = 0.6
KINDS = [WALL, MOSAIC, CAROUSEL, CLOUD, LARGE, STILLS, INSET]
CASES = [
    pytest.param(layout, count, id=f"{frame}-{kind}-{layout.cells}-{count}")
    for frame in CANVASES
    for kind in KINDS
    for layout in layouts(kind, frame)
    for count in layout.counts
]


def _picture(rng: random.Random, shape: str, name: str, *, faces: bool) -> ScenePicture:
    aspect = rng.choice((0.75, 0.5625)) if shape == "portrait" else rng.choice((4 / 3, 16 / 9))
    boxes = []
    for _ in range(rng.choice((0, 1, 2)) if faces else 0):
        high = rng.uniform(0.12, 0.25)
        wide = high / aspect * 0.8
        x, y = rng.uniform(0.15, 0.85 - wide), rng.uniform(0.15, 0.55)
        boxes.append(FaceBox(x, y, x + wide, y + high, named=False))
    return ScenePicture(aspect, tuple(boxes), key=name)


def _scene(layout, count: int, seed: int, *, faces: bool = False) -> tuple[Scene, list]:
    rng = random.Random(f"{layout}{count}{seed}")
    # The film's own photo, and three in four of the others, have the shape the places have.
    wants = layout.wants
    main = next(shape for shape in ("landscape", "portrait") if layout.takes(shape, (), empty=True))
    # The pictures of an inset run lie over a photo without people.
    rows = [_picture(rng, main, "p0", faces=faces and layout.kind != INSET)]
    for n in range(1, count):
        shape = wants if wants and rng.random() < 0.75 else rng.choice(("portrait", "landscape"))
        if not layout.shows(shape):
            shape = main
        rows.append(_picture(rng, shape, f"p{n}", faces=faces))
    times = group_times(layout.kind, count)
    moments = GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        None if times.leaves is None else times.leaves * BEAT,
        times.comfortable * BEAT,
        times.photo * BEAT,
    )
    canvas = CANVASES[layout.frame]
    side = (-1) ** seed
    look = {"seed": seed, "way": side, "tilt": side * rng.uniform(*(layout.lean or (0, 0)))}
    photo = full_screen(0, "p0", rows[0], canvas)
    cells = {"cells": layout.cells} if layout.options else {}
    return MAKES[layout.kind](canvas, rows, moments, look, photo, **cells), rows


def _corners(pose: Pose) -> np.ndarray:
    return cv2.boxPoints(((pose.x, pose.y), (pose.width, pose.height), pose.angle))


def _seen(picture: ScenePicture, pose: Pose, canvas: tuple[float, float]) -> list[float]:
    """How much of each face that counts is on the screen."""
    screen = np.array(cv2.boxPoints(((canvas[0] / 2, canvas[1] / 2), canvas, 0)), np.float32)
    shares = []
    for face in main_faces(picture):
        box = pose.crop.within(face)
        points = [
            turned((x - 0.5) * pose.width, (y - 0.5) * pose.height, pose.angle)
            for x, y in ((box.x1, box.y1), (box.x2, box.y1), (box.x2, box.y2), (box.x1, box.y2))
        ]
        there = np.array([(pose.x + x, pose.y + y) for x, y in points], np.float32)
        over, _ = cv2.intersectConvexConvex(there, screen)
        whole = face.area * pose.width * pose.height / (pose.crop.width * pose.crop.height)
        shares.append(over / whole)
    return shares


@pytest.mark.parametrize(("layout", "count"), CASES)
def test_every_picture_is_there_and_no_face_is_cut(layout, count):
    drawn = 0
    for seed in range(12):
        try:
            scene, rows = _scene(layout, count, seed, faces=True)
        except FacesCut as cut:
            # Named, so the group comes back with others in their places.
            assert cut.indices
            continue
        drawn += 1
        if layout.kind in (STILLS, INSET, CAROUSEL):
            assert len(scene.places) == count
            continue
        poses = scene.at(scene.stands[0] + 0.01).poses
        assert sorted(pose.index for pose in poses) == list(range(count))
        for pose in poses:
            assert all(
                share >= 0.95 for share in _seen(rows[pose.index], pose, CANVASES[layout.frame])
            )
    assert drawn >= 8


@pytest.mark.parametrize(("layout", "count"), [c for c in CASES if MOSAIC in c.id])
def test_a_mosaic_leaves_no_corner_bare(layout, count):
    width, height = CANVASES[layout.frame]
    edge = [(x, y) for x in np.linspace(0, width, 41) for y in (0, height)]
    edge += [(x, y) for y in np.linspace(0, height, 41) for x in (0, width)]
    for seed in range(12):
        scene, _ = _scene(layout, count, seed)
        poses = scene.at(scene.stands[0] + 0.01).poses
        for x, y in edge:
            # Within the space there is between two pictures.
            assert any(
                abs(across) <= pose.width / 2 + 30 and abs(down) <= pose.height / 2 + 30
                for pose in poses
                for across, down in [turned(x - pose.x, y - pose.y, -pose.angle)]
            )


@pytest.mark.parametrize(("layout", "count"), [c for c in CASES if WALL in c.id or MOSAIC in c.id])
def test_no_picture_of_a_grid_lies_over_another(layout, count):
    scene, _ = _scene(layout, count, 3)
    for a, b in combinations(scene.at(scene.stands[0] + 0.01).poses, 2):
        over, _ = cv2.intersectConvexConvex(_corners(a), _corners(b))
        assert over < 1


@pytest.mark.parametrize(("layout", "count"), CASES)
def test_nothing_jumps(layout, count):
    scene, _ = _scene(layout, count, 5)
    if layout.kind == STILLS:
        return
    for a, b in pairwise(scene.at(n / 60) for n in range(60 * 6)):
        before = {pose.index: pose for pose in a.poses}
        for pose in b.poses:
            old = before.get(pose.index)
            if old is not None and pose.presence > 0.2 and pose.index:
                assert np.hypot(pose.x - old.x, pose.y - old.y) < 130


@pytest.mark.parametrize(("layout", "count"), CASES)
def test_the_same_seed_looks_the_same_and_others_differently(layout, count):
    def look(seed: int) -> str:
        scene, _ = _scene(layout, count, seed)
        return repr([scene.at(t) for t in (0.9, 1.7, 2.6, 3.3)])

    looks = [look(seed) for seed in range(5)]
    assert looks == [look(seed) for seed in range(5)]
    assert len(set(looks)) == 5


def _of_shapes(share: float, orientation: str, seed: int):
    """A film with this share of upright pictures among wide ones, planned."""
    rng = random.Random(seed)
    cut = _film(110, seed=seed)

    def shaped(row):
        return replace(row, shape="portrait" if rng.random() < share else "landscape")

    known = cut.material
    shaped_material = replace(
        known,
        photos=tuple(map(shaped, known.photos)),
        extras=tuple(map(shaped, known.extras)),
    )
    return _planned(replace(cut, material=shaped_material), orientation)


@pytest.mark.parametrize("orientation", ["landscape", "square"])
def test_the_places_of_a_grid_have_the_shape_most_pictures_have(orientation):
    for share, usual in ((0.1, WIDE), (0.9, UPRIGHT)):
        cells = [
            unit.options[CELLS]
            for seed in range(8)
            for unit in _of_shapes(share, orientation, seed)
            if CELLS in unit.options
        ]
        assert cells
        assert cells.count(usual) >= 0.75 * len(cells)


@pytest.mark.parametrize("orientation", ["landscape", "square"])
def test_a_wide_and_a_square_film_get_the_kinds_an_upright_one_does(orientation):
    units = [unit for seed in range(8) for unit in _of_shapes(0.4, orientation, seed)]
    left_out = {STILLS, INSET} if orientation == "square" else set()
    assert {unit.effect for unit in units} == set(KINDS) - left_out
    for seed in range(8):
        plan = _of_shapes(0.4, orientation, seed)
        assert all(a.effect != b.effect for a, b in pairwise(plan))


def test_an_upright_films_plan_says_nothing_of_places():
    assert all(CELLS not in unit.options for unit in _planned(_film(110)))


@pytest.mark.parametrize("frame", [UPRIGHT, WIDE, SQUARE])
@pytest.mark.parametrize("kind", KINDS)
def test_a_group_is_drawn_with_every_picture_it_is_planned_with(kind, frame):
    """A planned picture without a place is dropped without a word, and the one before stays on."""
    for layout in layouts(kind, frame):
        for count in layout.counts:
            assert most_shown(kind, count, frame, layout.cells) == count
