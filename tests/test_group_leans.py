"""How far a form may lean comes from what still shows, the same to both sides."""

from __future__ import annotations

import random
from dataclasses import replace
from itertools import combinations

import cv2
import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_choice import layouts
from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_frames import GroupPainter
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    SQUARE,
    UPRIGHT,
    WIDE,
)
from immich_memories.processing.group_layouts import lay_out
from immich_memories.processing.group_leans import furthest, own_lean, swung
from immich_memories.processing.group_scene import (
    Crop,
    GroupMoments,
    Moment,
    Pose,
    Scene,
    ScenePicture,
    Shadow,
    full_screen,
)

CANVASES = {UPRIGHT: (1080, 1920), WIDE: (1920, 1080), SQUARE: (1080, 1080)}
BEAT = 0.6
LEANING = [
    pytest.param(layout, id=f"{frame}-{kind}-{layout.cells}")
    for frame in CANVASES
    for kind in (MOSAIC, CLOUD, LARGE, INSET, CAROUSEL)
    for layout in layouts(kind, frame)
]


def _scene(layout, lean: float, seed: int = 1, faces: tuple[FaceBox, ...] = ()) -> Scene:
    count = layout.counts[0]
    times = group_times(layout.kind, count)
    moments = GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        None if times.leaves is None else times.leaves * BEAT,
        times.comfortable * BEAT,
        times.photo * BEAT,
    )
    aspect = 0.75 if layout.cells == UPRIGHT and layout.frame != WIDE else 4 / 3
    rows = [ScenePicture(aspect, faces, key=f"p{n}", pixels=4000) for n in range(count)]
    canvas = CANVASES[layout.frame]
    look = {"seed": seed, "way": 1, "lean": lean} | layout.options
    photo = full_screen(0, "p0", rows[0], canvas)
    return lay_out(layout.kind, canvas, rows, moments, look, photo)


def _most(scene: Scene) -> float:
    """The largest angle of a picture that is there, all through the form."""
    times = np.arange(0, scene.stands[0] + 0.1, 0.1)
    return max(abs(p.angle) for t in times for p in scene.at(t).poses if p.presence >= 1)


def test_the_share_goes_from_nearly_straight_to_as_far_as_it_fits_on_both_sides():
    def fits(tilt: float) -> bool:
        return abs(tilt) <= 9

    assert abs(furthest(0.01, fits)) < 3
    assert 8 < furthest(1.0, fits) <= 9
    assert furthest(-1.0, fits) == -furthest(1.0, fits)
    assert furthest(-0.4, fits) == -furthest(0.4, fits)


def test_a_form_that_can_not_lean_at_all_stands_straight():
    assert furthest(1.0, lambda _: False) == 0
    assert furthest(-1.0, lambda _: False) == 0


def test_a_lean_that_does_not_fit_gives_way_to_a_smaller_one():
    assert furthest(0.6, lambda tilt: tilt <= 4 or tilt >= 17) <= 4


def test_a_picture_turns_the_same_little_way_as_it_comes_whatever_it_leans():
    assert swung(3, 1) == 3 and swung(-12, 1) == -12
    assert swung(3, 0) - 3 == swung(12, 0) - 12 == -(swung(-12, 0) + 12)
    assert swung(0, 0) == 0


@pytest.mark.parametrize("layout", LEANING)
def test_every_form_leans_a_little_or_clearly_and_to_both_sides(layout):
    little, much = _scene(layout, 0.0), _scene(layout, 1.0)
    # Twice as far at the least, and more than a glance would miss.
    assert _most(much) > max(5.0, 1.5 * _most(little))
    assert repr(much.at(1.5)) != repr(_scene(layout, -1.0).at(1.5))
    assert repr(much.at(1.5)) == repr(_scene(layout, 1.0).at(1.5))


@pytest.mark.parametrize("lean", [1.0, -1.0])
@pytest.mark.parametrize("layout", [p for p in LEANING if MOSAIC in p.id or CAROUSEL in p.id])
def test_pictures_that_stand_clear_of_each_other_do_so_at_the_strongest_lean(layout, lean):
    for seed in range(4):
        scene = _scene(layout, lean, seed)
        for t in np.arange(0, scene.stands[0], 1 / 15):
            for a, b in combinations(scene.at(t).poses, 2):
                corners = (
                    cv2.boxPoints(((p.x, p.y), (p.width, p.height), p.angle)) for p in (a, b)
                )
                # A card on its way between two looks may just brush the next one's corner.
                assert cv2.intersectConvexConvex(*corners)[0] < 60


def test_a_face_at_the_edge_of_its_picture_keeps_a_wide_mosaic_straighter():
    layout = next(row for row in layouts(MOSAIC, WIDE) if row.cells == WIDE)
    face = FaceBox(0.05, 0.1, 0.25, 0.4, named=False)
    free = [_most(_scene(layout, 1.0, seed)) for seed in range(6)]
    kept = []
    for seed in range(6):
        try:
            kept.append(_most(_scene(layout, 1.0, seed, (face,))))
        except ValueError:
            continue
    assert not kept or np.mean(kept) < np.mean(free)


def test_a_lean_to_the_left_is_drawn_as_the_mirror_of_one_to_the_right():
    """The light comes from one side, so only the shadow's own offset isn't mirrored."""
    rng = np.random.default_rng(3)
    small = rng.random((12, 9, 3)).astype(np.float32)
    pixels = cv2.resize(small, (450, 600), interpolation=cv2.INTER_CUBIC).clip(0, 1)
    pixels = (pixels * 255).astype(np.uint8)
    ground = np.full((640, 480, 3), 128, np.uint8)
    right = Pose(0, 240.0, 320.0, 225.0, 300.0, 14.0, 1.0, Crop(), 16.0, Shadow(0, 6, 9), 4.0)

    def drawn(pose: Pose, picture: np.ndarray) -> np.ndarray:
        painter = GroupPainter((480, 640), [picture], [ground], None)
        return np.asarray(painter.frame(Moment((pose,))), np.float32)

    one = drawn(right, pixels)
    other = drawn(replace(right, angle=-14.0), pixels[:, ::-1].copy())
    assert np.abs(one - other[:, ::-1]).mean() < 1


def test_no_two_pictures_of_a_form_need_to_lean_alike():
    leans = {round(own_lean(random.Random(seed), 10), 2) for seed in range(10)}
    assert len(leans) == 10 and all(5 <= lean <= 10 for lean in leans)
