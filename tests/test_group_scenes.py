"""The wall and the mosaic in motion: even grids, whole faces, everything on the beat, and a look
of its own for every seed."""

from __future__ import annotations

import math
from itertools import combinations, pairwise

import cv2
import numpy as np
import pytest

from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_grids import MOSAIC, WALL, Grid, grids, most_shown, whole_grid
from immich_memories.processing.group_layouts import lay_out
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_scene import (
    FacesCut,
    Ground,
    GroupMoments,
    NoPlace,
    Scene,
    ScenePicture,
    crop_to,
    full_screen,
)
from immich_memories.processing.group_wall import wall

CANVAS = (720, 1280)
BEAT = 0.6
WHOLE = {WALL: 16, MOSAIC: 9}
MOMENTS = {
    WALL: GroupMoments(tuple(BEAT * n for n in (2, 3, 4, 5)), None, 11 * BEAT),
    MOSAIC: GroupMoments(tuple(BEAT * n for n in (1, 2, 3)), 10 * BEAT, 13 * BEAT),
}


def _scene(kind: str, seed: int = 1, *, count: int = 0, tilt: float = 8, way: int = 1, **pictures):
    count = count or WHOLE[kind]
    rows = [ScenePicture(0.75, *pictures.get(f"p{n}", ())) for n in range(count)]
    look = {"seed": seed, "way": way, "tilt": tilt}
    photo = full_screen(0, "photo", rows[0], CANVAS)
    return (wall if kind == WALL else mosaic)(CANVAS, rows, MOMENTS[kind], look, photo)


def _corners(pose) -> np.ndarray:
    return cv2.boxPoints(((pose.x, pose.y), (pose.width, pose.height), pose.angle))


def _face(x: float, y: float, wide: float = 0.1) -> FaceBox:
    return FaceBox(x - wide / 2, y - wide / 2, x + wide / 2, y + wide / 2, named=False)


def _split(canvas, rows, seed=7):
    photo = full_screen(0, "chosen", rows[0], canvas)
    moments = GroupMoments((2 * BEAT,), 8 * BEAT, 10 * BEAT)
    return lay_out("split", canvas, rows, moments, {"seed": seed}, photo)


@pytest.mark.parametrize(("canvas", "shape"), [((1920, 1080), 0.75), ((1080, 1920), 4 / 3)])
def test_a_pair_slides_together_and_fills_both_halves_without_cutting_faces(canvas, shape):
    rows = [ScenePicture(shape, (_face(0.35, 0.4),)), ScenePicture(shape, (_face(0.8, 0.7),))]
    scene = _split(canvas, rows)
    assert scene.alone == (0, 2 * BEAT)
    assert scene.stands == pytest.approx((3 * BEAT, 7 * BEAT))
    for beat in (0, 2, 8, 10):
        (photo,) = scene.at(beat * BEAT).poses
        assert photo.index == 0 and (photo.width, photo.height) == canvas
    axis = 0 if canvas[0] > canvas[1] else 1
    held = scene.at(5 * BEAT).poses
    assert len(held) == 2 and held == _split(canvas, rows).at(5 * BEAT).poses
    assert held != _split(canvas, rows, seed=2).at(5 * BEAT).poses
    centres = sorted((pose.x, pose.y)[axis] for pose in held)
    assert centres == [canvas[axis] / 4, 3 * canvas[axis] / 4]
    for pose, row in zip(held, rows, strict=True):
        assert (pose.width, pose.height)[axis] == canvas[axis] / 2
        assert (pose.width, pose.height)[1 - axis] == canvas[1 - axis]
        for face in row.faces:
            visible = pose.crop.within(face).area * pose.crop.width * pose.crop.height
            assert visible == pytest.approx(face.area)
    widths = []
    for at in np.linspace(2.01, 3, 10):
        main, partner = scene.at(at * BEAT).poses
        widths.append((main.width, main.height)[axis])
        assert main.width / main.height == pytest.approx(shape * main.crop.width / main.crop.height)
        edge = sorted([_corners(pose)[:, axis] for pose in (main, partner)], key=min)
        assert max(edge[0]) == pytest.approx(min(edge[1]), abs=0.01)
    assert all(a > b for a, b in pairwise(widths))


@pytest.mark.parametrize(
    ("canvas", "partner"),
    [
        ((1080, 1080), ScenePicture(0.75)),
        ((1920, 1080), ScenePicture(1)),
        ((1920, 1080), ScenePicture(1.5)),
        ((1920, 1080), ScenePicture(0.5, (_face(0.5, 0.1), _face(0.5, 0.9)))),
        ((1920, 1080), ScenePicture(0.5, (_face(0.5, 0.1, 0.03), _face(0.5, 0.9)))),
        ((1920, 1080), ScenePicture(0.5, thing=_face(0.5, 0.5, 0.8))),
    ],
)
def test_a_pair_without_two_safe_crops_stays_plain(canvas, partner):
    with pytest.raises(NoPlace):
        _split(canvas, [ScenePicture(0.75), partner])


def _inset_burst(canvas, face, seed=7):
    rows = [ScenePicture(canvas[0] / canvas[1], (face,))]
    rows.extend(ScenePicture(shape) for shape in (0.75, 1.5, 0.75, 1.5))
    photo = full_screen(0, "chosen", rows[0], canvas)
    moments = GroupMoments(tuple(BEAT * n for n in range(2, 6)), 7 * BEAT, 8 * BEAT)
    return lay_out("inset_burst", canvas, rows, moments, {"seed": seed, "lean": 0.7}, photo)


@pytest.mark.parametrize("canvas", [(1080, 1920), (1920, 1080)])
def test_one_window_stays_clear_of_the_face_and_changes_picture_on_each_beat(canvas):
    face = _face(0.35, 0.4, 0.2)
    scene = _inset_burst(canvas, face)
    assert len(scene.at(0).poses) == len(scene.at(8 * BEAT).poses) == 1
    places = set()
    for beat in range(3, 6):
        for offset, index in [(-0.001, beat - 2), (0, beat - 1)]:
            photo, window = scene.at(beat * BEAT + offset).poses
            assert (photo.index, window.index, window.presence) == (0, index, 1)
            places.add((window.x, window.y, window.width, window.height, window.angle))
    assert len(places) == 1
    assert scene.places == _inset_burst(canvas, face).places
    assert scene.places != _inset_burst(canvas, face, seed=2).places
    axis = 0 if canvas[0] > canvas[1] else 1
    for t in np.arange(0, 8 * BEAT, 1 / 30):
        photo, *shown = scene.at(t).poses
        visible = photo.crop.within(face)
        edge = (visible.x2, visible.y2)[axis] * canvas[axis]
        for window in shown:
            assert _corners(window)[:, axis].min() > edge


def test_the_inset_burst_refuses_a_photo_with_no_room_beside_the_faces():
    with pytest.raises(NoPlace) as error:
        _inset_burst((1080, 1920), _face(0.5, 0.5, 0.95))
    assert error.value.indices == (0,)


@pytest.mark.parametrize("count", [3, 8])
def test_an_inset_burst_refuses_too_few_or_too_many_pictures(count):
    rows = [ScenePicture(0.75)] * count
    photo = full_screen(0, "chosen", rows[0], CANVAS)
    moments = GroupMoments(tuple(BEAT * n for n in range(2, count + 1)), 6.0, 6.6)
    with pytest.raises(ValueError, match="three to six"):
        lay_out("inset_burst", CANVAS, rows, moments, {"seed": 1}, photo)


def _stack(seed=1, count=7, canvas=(1080, 1920), *, at_edge=False):
    rows = [ScenePicture(0.75, (_face(0.5, 0.4),))] * count
    if at_edge:
        rows[3] = ScenePicture(0.75, (_face(0.05, 0.5),))
    photo = full_screen(0, "chosen", rows[0], canvas)
    moments = GroupMoments(
        tuple(n * BEAT for n in range(count - 1)),
        count * BEAT,
        (count + 3) * BEAT,
        (count - 1) * BEAT,
    )
    return lay_out("stack", canvas, rows, moments, {"seed": seed, "lean": 0.6}, photo)


@pytest.mark.parametrize("count", [5, 6, 7])
@pytest.mark.parametrize("canvas", [(1080, 1920), (1920, 1080)])
def test_the_stack_turns_one_way_and_opens_onto_the_film_photo(count, canvas):
    scene = _stack(count=count, canvas=canvas)
    assert scene.grounds == (Ground(0),)
    for n in range(count):
        for at in (0, 0.5, 0.999):
            top = scene.at((n + at) * BEAT).poses[-1]
            assert top.index == (n + 1) % count
            assert top.presence == 1
            if n < count - 1:
                assert top.border > 0 and top.shadow
                assert np.all((_corners(top) >= 0) & (_corners(top) <= canvas))
    pile = scene.at((count - 1) * BEAT).poses
    assert len({pose.angle for pose in pile}) == count
    turns = [scene.at(n * BEAT / 2).poses[0].angle for n in range(2 * (count - 1) + 1)]
    assert 12 <= abs(turns[-1] - turns[0]) <= 20
    assert np.diff(turns) == pytest.approx(np.diff(turns)[0])
    assert scene.alone[0] == pytest.approx(count * BEAT)
    for at in (count, count + 1, count + 2.99):
        end = scene.at(at * BEAT)
        assert end.alone == 1 and end.photo.index == 0
        assert (end.photo.width, end.photo.height, end.photo.angle) == (*canvas, 0)


def test_the_seed_decides_the_turn_and_the_lean_of_each_print():
    def poses(seed):
        scene = _stack(seed)
        return [scene.at(t).poses for t in (0.0, 1.8, 3.6)]

    assert poses(4) == poses(4)
    assert poses(4) != poses(5)
    turns = [rows[-1][0].angle - rows[0][0].angle for rows in map(poses, range(8))]
    assert min(turns) < 0 < max(turns)


def test_a_stack_refuses_a_print_whose_frame_would_cover_a_face():
    with pytest.raises(FacesCut) as cut:
        _stack(at_edge=True)
    assert cut.value.indices == (3,)


def test_four_pictures_do_not_make_a_stack():
    assert most_shown("stack", 4) is None


@pytest.mark.parametrize(("seed", "seconds"), [(0, 0.1), (1, 0.12)])
def test_a_burst_keeps_the_photos_crop_from_the_first_frame_to_the_last(seed, seconds):
    pictures = [ScenePicture(1.0, (_face(0.25, 0.5),)), *[ScenePicture(1.0)] * 4]
    canvas = (1080, 1920)
    photo = full_screen(0, "chosen", pictures[0], canvas)
    times = GroupMoments((0, 0.1, 0.2, 0.3), None, 1.6, 0.4)
    scene = lay_out("burst", canvas, pictures, times, {"seed": seed}, photo)
    for n, index in enumerate([1, 2, 3, 4, 0]):
        (shown,) = scene.at(n * seconds).poses
        assert shown.index == index
        assert shown.crop == photo.whole.crop
        assert scene.at(n * seconds) == scene.at((n + 0.8) * seconds)
    assert scene.at(4 * seconds) == scene.at(times.seconds)
    assert scene.alone[0] == pytest.approx(4 * seconds)


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_every_grid_is_full_and_no_picture_lies_over_another(kind):
    for grid in grids(kind):
        columns, rows = grid.columns, grid.rows
        scene = _scene(kind, count=columns * rows)
        poses = scene.at(scene.stands[0]).poses
        assert sorted(pose.index for pose in poses) == list(range(columns * rows))
        assert len({(round(pose.width), round(pose.height)) for pose in poses}) == 1
        for a, b in combinations(poses, 2):
            over, _ = cv2.intersectConvexConvex(
                _corners(a).astype(np.float32), _corners(b).astype(np.float32)
            )
            assert over < 1


@pytest.mark.parametrize(
    ("kind", "pictures", "grid"),
    [(WALL, 19, Grid(4, 4)), (WALL, 8, None), (MOSAIC, 11, Grid(3, 3)), (MOSAIC, 5, None)],
)
def test_the_largest_grid_the_pictures_fill(kind, pictures, grid):
    assert whole_grid(kind, pictures) == grid


@pytest.mark.parametrize("make", [wall, mosaic])
def test_a_grid_with_an_empty_place_is_refused(make):
    rows = [ScenePicture(0.75)] * 10
    photo = full_screen(0, "photo", rows[0], CANVAS)
    with pytest.raises(ValueError, match="no empty place"):
        make(CANVAS, rows, MOMENTS[MOSAIC], {"seed": 1, "way": 1, "tilt": 7}, photo)


def test_the_wall_opens_on_its_photo_and_stands_to_the_end():
    scene = _scene(WALL)
    (main,) = scene.at(0.0).poses
    assert main.index == 0
    assert np.ptp(_corners(main), axis=0) == pytest.approx(
        (max(CANVAS[0], main.width), max(CANVAS[1], main.height))
    )
    assert scene.alone[1] >= 1.5 * BEAT
    stands = scene.stands[0]
    assert stands <= 11 * BEAT - 2.5
    assert scene.at(stands) == scene.at(11 * BEAT)


def test_the_mosaics_columns_land_on_the_beats_and_its_photo_too():
    scene = _scene(MOSAIC)
    still = {pose.index: pose for pose in scene.at(scene.stands[0]).poses}
    # The middle picture of each column is there a few frames after its beat, no two at once.
    middles = [still[index] for index in still if abs(still[index].y - CANVAS[1] / 2) < 130]
    landed = []
    for pose in middles:
        track = [(t, {p.index: p for p in scene.at(t).poses}.get(pose.index)) for t in _every()]
        off = [t for t, p in track if p is None or math.hypot(p.x - pose.x, p.y - pose.y) > 2]
        landed.append(max(t for t in off if t < 3))
    assert [round(at / BEAT) for at in sorted(landed)] == [1, 2, 3]

    leaves = 10 * BEAT
    assert scene.stands[1] == pytest.approx(leaves - 20 / 30)
    assert scene.stands[1] - scene.stands[0] >= 2.0
    assert scene.at(leaves).alone == 1.0


def _every(step: float = 1 / 30) -> list[float]:
    return [n * step for n in range(100)]


def test_the_photo_comes_forward_to_lie_exactly_over_itself():
    scene = _scene(MOSAIC, p0=((_face(0.3, 0.3),),))
    last = scene.at(10 * BEAT - 1e-6).poses[-1]
    full = scene.at(10 * BEAT).photo
    # A point of the picture, in the tile and full screen.
    for x, y in ((0.3, 0.3), (0.5, 0.6)):
        tile = (
            last.x + (x - last.crop.x) / last.crop.width * last.width,
            last.y + (y - last.crop.y) / last.crop.height * last.height,
        )
        whole = (
            CANVAS[0] / 2 + (x - full.crop.x) / full.crop.width * full.width,
            CANVAS[1] / 2 + (y - full.crop.y) / full.crop.height * full.height,
        )
        assert tile == pytest.approx(whole, abs=0.5)
    assert last.angle == pytest.approx(0, abs=0.01)


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_nothing_jumps(kind):
    scene = _scene(kind, 5)
    for a, b in pairwise(scene.at(t) for t in _every(1 / 60)):
        before = {pose.index: pose for pose in a.poses}
        for pose in b.poses:
            old = before.get(pose.index)
            if old is not None and pose.index != 0:
                assert math.hypot(pose.x - old.x, pose.y - old.y) < 0.09 * CANVAS[1]


def _look(scene: Scene) -> list[tuple[float, ...]]:
    return [
        (pose.index, round(pose.x), round(pose.y), round(pose.angle, 1), round(pose.width))
        for t in (0.8, 1.6, 2.2, 5.0)
        for pose in scene.at(t).poses
    ]


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_the_same_seed_moves_the_same_and_every_other_one_differently(kind):
    looks = [_look(_scene(kind, seed)) for seed in range(8)]
    assert looks == [_look(_scene(kind, seed)) for seed in range(8)]
    assert all(a != b for a, b in combinations(looks, 2))


def test_the_look_says_how_the_mosaic_leans_and_which_way_it_comes():
    left, right = _scene(MOSAIC, tilt=-9), _scene(MOSAIC, tilt=9)
    assert {pose.angle for pose in left.at(3.5).poses} == {-9}
    assert {pose.angle for pose in right.at(3.5).poses} == {9}

    def first(way: int) -> dict[int, float]:
        scene = _scene(MOSAIC, way=way, tilt=0)
        return {row: glides.off for row, glides in enumerate(scene.glides)}

    down, up = first(1), first(-1)
    assert all(down[n] == pytest.approx(-up[n]) for n in down)
    # Neighbours come from opposite sides.
    assert down[0] * down[1] < 0 < down[0] * down[2]


@pytest.mark.parametrize("kind", [WALL, MOSAIC])
def test_no_face_is_cut_by_its_place_or_by_the_edge_of_the_screen(kind):
    faces = {f"p{n}": ((_face(0.2 + 0.04 * n, 0.15 + 0.045 * n),),) for n in range(1, WHOLE[kind])}
    scene = _scene(kind, **faces)
    for index, place in enumerate(scene.places):
        for face in faces.get(f"p{index}", ((),))[0]:
            crop = place.crop
            assert abs((face.x1 + face.x2) / 2 - crop.x) <= (crop.width - 0.096) / 2
            assert abs((face.y1 + face.y2) / 2 - crop.y) <= (crop.height - 0.096) / 2
            x = place.x + ((face.x1 + face.x2) / 2 - crop.x) / crop.width * place.width
            assert 0 < x < CANVAS[0]


@pytest.mark.parametrize("make", [wall, mosaic])
def test_a_picture_whose_faces_fit_nowhere_is_named(make):
    count = 16 if make is wall else 9
    rows = [ScenePicture(0.75)] * count
    rows[3] = ScenePicture(2.0, (_face(0.1, 0.5), _face(0.9, 0.5)))
    photo = full_screen(0, "photo", rows[0], CANVAS)
    kind = WALL if make is wall else MOSAIC
    with pytest.raises(FacesCut) as cut:
        make(CANVAS, rows, MOMENTS[kind], {"seed": 1, "way": 1, "tilt": 7}, photo)
    assert cut.value.indices == (3,)


@pytest.mark.parametrize("aspect", [0.75, 4 / 3, 0.5625, 0.5])
def test_a_photo_fills_the_screen_when_its_faces_allow(aspect):
    photo = full_screen(0, "photo", ScenePicture(aspect, (_face(0.5, 0.4),)), CANVAS)
    assert photo.fills
    assert photo.crop.width * aspect / photo.crop.height == pytest.approx(9 / 16)


@pytest.mark.parametrize("scale_mode", ["fit", "blur"])
@pytest.mark.parametrize("shape", [0.5, 1.5])
def test_a_group_keeps_the_whole_photo_on_its_own_screen(scale_mode, shape):
    picture = ScenePicture(shape, (_face(0.5, 0.4),), scale_mode=scale_mode)
    photo = full_screen(0, "photo", picture, CANVAS)

    assert photo.crop.width == photo.crop.height == 1
    assert photo.width / photo.height == pytest.approx(shape)
    assert photo.width == CANVAS[0] or photo.height == CANVAS[1]


def test_a_photo_that_would_lose_a_face_shows_as_much_as_its_faces_need():
    faces = (_face(0.2, 0.5), _face(0.75, 0.5))
    photo = full_screen(0, "photo", ScenePicture(1.5, faces), CANVAS)
    assert not photo.fills
    assert photo.width == CANVAS[0]
    assert photo.crop.width < 1
    for face in faces:
        assert abs((face.x1 + face.x2) / 2 - photo.crop.x) < photo.crop.width / 2


def test_a_face_past_the_pictures_edge_counts_only_inside_it():
    """Immich draws a box around a face at the edge a little past the picture."""
    face = FaceBox(-0.05, 0.3, 0.4, 0.7, named=False)
    crop = crop_to(ScenePicture(0.75, (face,)), 0.55)
    assert crop is not None
    assert crop.x == pytest.approx(crop.width / 2)


@pytest.mark.parametrize(("left", "right"), [(0.0, 0.3), (0.6, 0.95)], ids=["left", "right"])
def test_a_picture_without_faces_shows_what_it_was_taken_of(left, right):
    thing = FaceBox(left, 0.2, right, 0.8, named=False)

    crop = crop_to(ScenePicture(1.5, thing=thing), 0.75)

    assert crop is not None
    assert crop.within(thing).x1 >= 0 and crop.x - crop.width / 2 <= left
    assert crop.x + crop.width / 2 >= right


def test_a_picture_nobody_can_tell_the_subject_of_shows_its_middle():
    crop = crop_to(ScenePicture(1.5), 0.75)

    assert crop is not None and (crop.x, crop.y) == (0.5, 0.5)
