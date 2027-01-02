"""The layouts that aren't grids, in motion: cloud, carousel, large and small, quick stills and
inset run. Whole faces, everything on its beat, and a look of its own for every seed."""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import combinations, pairwise

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.processing.group_carousel import carousel
from immich_memories.processing.group_cloud import cloud
from immich_memories.processing.group_frames import GroupPainter, blurred_canvas
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    INSET,
    LARGE,
    STILLS,
    least_shown,
    most_shown,
)
from immich_memories.processing.group_in_turn import quick_stills
from immich_memories.processing.group_inset import inset_run
from immich_memories.processing.group_large import large_and_small
from immich_memories.processing.group_scene import (
    LEAST_SEEN_CUT,
    Crop,
    FacesCut,
    GroupMoments,
    Pose,
    Scene,
    ScenePicture,
    enlarged,
    full_screen,
)

CANVAS = (1080, 1920)
BEAT = 0.6
MAKES = {
    CLOUD: (cloud, 9),
    CAROUSEL: (carousel, 7),
    LARGE: (large_and_small, 5),
    STILLS: (quick_stills, 5),
    INSET: (inset_run, 4),
}
KINDS = list(MAKES)


def _face(x: float, y: float, wide: float = 0.1) -> FaceBox:
    return FaceBox(x - wide / 2, y - wide / 2, x + wide / 2, y + wide / 2, named=False)


def _seconds(kind: str, count: int = 0) -> float:
    return group_times(kind, count or MAKES[kind][1]).comfortable * BEAT


def _scene(kind: str, seed: int = 1, *, count: int = 0, rows=None, tilt: float = 4) -> Scene:
    make, usual = MAKES[kind]
    rows = rows or [ScenePicture(0.75, key=f"p{n}") for n in range(count or usual)]
    times = group_times(kind, len(rows))
    moments = GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        None if times.leaves is None else times.leaves * BEAT,
        times.comfortable * BEAT,
        times.photo * BEAT,
    )
    photo = full_screen(0, "p0", rows[0], CANVAS)
    return make(CANVAS, rows, moments, {"seed": seed, "way": 1, "tilt": tilt}, photo)


def _frames(kind: str, count: int = 0) -> list[float]:
    return [n / 30 for n in range(int(_seconds(kind, count) * 30 + 1e-6))]


@pytest.mark.parametrize("kind", KINDS)
def test_every_picture_shows_whatever_their_number(kind):
    for count in range(least_shown(kind), most_shown(kind, 99) + 1):
        scene = _scene(kind, count=count)
        seen = {pose.index for t in _frames(kind, count) for pose in scene.at(t).poses}
        assert seen == set(range(count))


@pytest.mark.parametrize("kind", KINDS)
def test_its_photo_is_alone_on_the_screen_long_enough_to_be_seen(kind):
    scene = _scene(kind)
    start, end = scene.alone
    end = min(end, _seconds(kind))
    assert end - start >= 0.6
    for t in (start + 1 / 30, end - 1 / 30):
        moment = scene.at(t)
        if moment.alone < 1:
            (pose,) = moment.poses
            assert pose.index == 0
            assert pose.width >= CANVAS[0]
            assert pose.height >= CANVAS[1]


@pytest.mark.parametrize("kind", [CLOUD, LARGE, CAROUSEL])
def test_nothing_jumps(kind):
    scene = _scene(kind, 5)
    for a, b in pairwise(scene.at(t) for t in _frames(kind)):
        before = {pose.index: pose for pose in a.poses}
        for pose in b.poses:
            old = before.get(pose.index)
            if old is not None and pose.index != 0:
                assert math.hypot(pose.x - old.x, pose.y - old.y) < 0.12 * CANVAS[1]


@pytest.mark.parametrize("kind", [CLOUD, LARGE])
def test_it_stands_still_to_be_looked_at(kind):
    scene = _scene(kind)
    start, end = scene.stands
    end = min(end, _seconds(kind))
    assert end - start >= 1.2
    assert scene.at(start) == scene.at(end - 1e-6)


def test_a_cloud_lies_complete_long_enough_to_see_every_picture():
    for seed in range(30):
        scene = _scene(CLOUD, seed)
        start, end = scene.stands
        assert end - start >= 3.0, seed
        assert {pose.index for pose in scene.at(start).poses} == set(range(MAKES[CLOUD][1]))


def _look(scene: Scene, kind: str) -> list[tuple[float, ...]]:
    return [
        (
            pose.index,
            round(pose.x),
            round(pose.y),
            round(pose.angle, 1),
            round(pose.width),
            round(pose.crop.width, 4),
        )
        for t in np.arange(0.3, _seconds(kind), 0.4)
        for pose in scene.at(float(t)).poses
    ]


@pytest.mark.parametrize("kind", KINDS)
def test_the_same_seed_moves_the_same_and_every_other_one_differently(kind):
    looks = [_look(_scene(kind, seed), kind) for seed in range(8)]
    assert looks == [_look(_scene(kind, seed), kind) for seed in range(8)]
    pairs = [a != b for a, b in combinations(looks, 2)]
    # A quick still only goes in or out, so now and then two seeds go the same way.
    assert any(pairs) if kind == STILLS else all(pairs)


def test_the_pictures_come_in_on_their_beats():
    carousel_ = _scene(CAROUSEL)
    for number in range(1, 7):
        # Just past its beat, a card is the one in the middle.
        middle = min(
            carousel_.at(number * 2 * BEAT + 0.25).poses, key=lambda p: abs(p.x - CANVAS[0] / 2)
        )
        assert middle.index == (0 if number == 6 else number + 1)
    stills = _scene(STILLS)
    for number in range(1, 5):
        beat = number * 2 * BEAT
        assert stills.at(beat - 0.02).poses[0].index == number - 1
        assert stills.at(beat + 0.001).poses[0].index == number
    for kind, first in ((INSET, 2), (LARGE, 3)):
        scene = _scene(kind)
        step = 3 if kind == INSET else 2
        for number in range(1, MAKES[kind][1]):
            beat = (first + step * (number - 1)) * BEAT
            assert number not in {pose.index for pose in scene.at(beat - 0.6).poses}
            (there,) = (pose for pose in scene.at(beat + 0.45).poses if pose.index == number)
            assert there.presence == 1


def test_a_cut_shows_on_the_frame_nearest_to_its_beat():
    rows = [ScenePicture(0.75, key=f"p{n}") for n in range(3)]
    photo = full_screen(0, "p0", rows[0], CANVAS)
    beats = (35.3 / 30, 70.6 / 30)
    scene = quick_stills(CANVAS, rows, GroupMoments(beats, None, 4.0), {"seed": 1}, photo)
    assert scene.at(34 / 30).poses[0].index == 0
    assert scene.at(35 / 30).poses[0].index == 1


@pytest.mark.parametrize(
    ("kind", "places"),
    [(LARGE, [1, 2, 3, 4]), (CAROUSEL, [1, 3, 6]), (STILLS, [1, 2]), (INSET, [1, 2])],
)
def test_no_face_is_cut_by_its_place(kind, places):
    rows = [ScenePicture(0.75, key=f"p{n}") for n in range(MAKES[kind][1])]
    for n in places:
        rows[n] = ScenePicture(1.5, (_face(0.12 + 0.12 * n, 0.3),), key=f"p{n}")
    scene = _scene(kind, rows=rows)
    for t in _frames(kind):
        for pose in scene.at(t).poses:
            for face in rows[pose.index].faces:
                assert pose.crop.within(face).area == pytest.approx(
                    _whole(pose.crop, face), rel=LEAST_SEEN_CUT
                )


def _whole(crop, face: FaceBox) -> float:
    """How large the face would be in this crop if none of it were lost."""
    return face.area / (crop.width * crop.height)


def test_no_print_of_a_cloud_hangs_in_front_of_a_face():
    rows = [ScenePicture(0.75, (_face(0.5, 0.4, 0.3),), key=f"p{n}") for n in range(8)]
    for seed in range(4):
        scene = _scene(CLOUD, seed, rows=rows)
        poses = scene.at(scene.stands[0]).poses
        for number, pose in enumerate(poses):
            x, y = pose.x, pose.y - 0.1 * pose.height
            assert 0 < x < CANVAS[0]
            assert 0 < y < CANVAS[1]
            for other in poses[number + 1 :]:
                over = abs(other.x - x) < other.width / 2 and abs(other.y - y) < other.height / 2
                assert not over


def _seen(scene: Scene) -> dict[int, float]:
    """The share of each print that no other one covers, while everything stands still."""
    y, x = np.mgrid[0 : CANVAS[1] : 10, 0 : CANVAS[0] : 10] + 5.0
    on_top, areas = np.full(x.shape, -1), {}
    for pose in scene.at(scene.stands[0]).poses:
        lean = math.radians(pose.angle)
        across = (x - pose.x) * math.cos(lean) + (y - pose.y) * math.sin(lean)
        down = (y - pose.y) * math.cos(lean) - (x - pose.x) * math.sin(lean)
        on_top[(abs(across) < pose.width / 2) & (abs(down) < pose.height / 2)] = pose.index
        areas[pose.index] = pose.width * pose.height / 100
    return {index: np.sum(on_top == index) / area for index, area in areas.items()}


def test_no_print_of_a_cloud_disappears_behind_the_others():
    """Wide pictures take the most room, and a face on some of them draws the others' places."""
    for faces in (0, 3):
        rows = [
            ScenePicture(4 / 3, (_face(0.5, 0.4, 0.2),) if 0 < n <= faces else (), key=f"p{n}")
            for n in range(9)
        ]
        for seed in range(60):
            assert min(_seen(_scene(CLOUD, seed, rows=rows)).values()) > 0.35, (faces, seed)


def test_a_cloud_names_the_pictures_whose_faces_it_would_hide():
    """Faces from edge to edge on nine prints: no arrangement shows them all."""
    rows = [ScenePicture(0.75, (_face(0.5, 0.5, 0.98),), key=f"p{n}") for n in range(10)]
    with pytest.raises(FacesCut) as cut:
        _scene(CLOUD, rows=rows)
    assert 0 not in cut.value.indices
    assert cut.value.indices


def test_the_inset_run_keeps_clear_of_the_faces():
    for y in (0.3, 0.75):
        rows = [
            ScenePicture(0.75, (_face(0.5, y, 0.2),) if n == 0 else (), key=f"p{n}")
            for n in range(4)
        ]
        scene = _scene(INSET, rows=rows)
        photo, *_, window = scene.at(scene.stands[0]).poses
        shown = photo.crop.within(rows[0].faces[0])
        top = photo.y - photo.height / 2
        faces = (top + shown.y1 * photo.height, top + shown.y2 * photo.height)
        reach = window.height / 2
        assert window.y - reach > faces[1] or window.y + reach < faces[0]


@pytest.mark.parametrize("wide", [False, True])
def test_an_inset_stays_clear_of_a_face_through_the_whole_move(wide):
    canvas = CANVAS[::-1] if wide else CANVAS
    face = _face(0.5, 0.5)
    main = ScenePicture(canvas[0] / canvas[1], (face,))
    moves = (Crop(0.45, 0.45, 0.9, 0.9), Crop(0.55, 0.55, 0.9, 0.9))
    photo = replace(full_screen(0, "main", main, canvas), moves=moves)
    moments = GroupMoments((1.2, 3.0), 4.8, 4.8, 0.0)
    scene = inset_run(
        canvas,
        [main, ScenePicture(1.5), ScenePicture(0.75)],
        moments,
        {"seed": 1, "tilt": 8.0},
        photo,
    )

    for t in _frames(INSET, 3):
        behind, *windows = scene.at(t).poses
        shown = behind.crop.within(face)
        low, high = (shown.x1, shown.x2) if wide else (shown.y1, shown.y2)
        size = canvas[0] if wide else canvas[1]
        for window in windows:
            centre = window.x if wide else window.y
            along, across = (window.width, window.height) if wide else (window.height, window.width)
            angle = math.radians(abs(window.angle))
            reach = (along * math.cos(angle) + across * math.sin(angle)) / 2
            assert centre - reach > high * size or centre + reach < low * size


def test_an_inset_run_needs_room_beside_the_faces():
    rows = [
        ScenePicture(0.75, (_face(0.5, 0.5, 0.9),) if n == 0 else (), key=f"p{n}") for n in range(4)
    ]
    with pytest.raises(ValueError, match="no room"):
        _scene(INSET, rows=rows)


@pytest.mark.parametrize("count", [3, 4, 5])
def test_large_and_small_leaves_no_empty_place(count):
    """Two or three around it are spread on both sides, never as if a fourth were missing."""
    scene = _scene(LARGE, count=count)
    small = [pose for pose in scene.at(scene.stands[0]).poses if pose.index]
    above = [pose.x for pose in small if pose.y < CANVAS[1] / 2]
    below = [pose.x for pose in small if pose.y > CANVAS[1] / 2]
    for row in (above, below):
        assert abs(sum(row) / len(row) - CANVAS[0] / 2) < 40


def _large_print(aspect: float, faces: tuple[FaceBox, ...] = ()) -> Pose:
    """The group's photo among the small ones, once everything stands."""
    rows = [ScenePicture(aspect if n == 0 else 0.75, faces if n == 0 else ()) for n in range(4)]
    scene = _scene(LARGE, rows=rows)
    return next(pose for pose in scene.at(scene.stands[0]).poses if pose.index == 0)


def test_a_panorama_is_a_large_print_too():
    """As a strip it would hardly be larger than the small ones around it."""
    print_ = _large_print(2.4)
    assert print_.width / print_.height == pytest.approx(1.5)
    shown = 2.4 * print_.crop.width / print_.crop.height
    assert shown == pytest.approx(1.5)


def test_the_part_of_a_panorama_on_the_large_print_has_its_people():
    face = _face(0.85, 0.5)
    crop = _large_print(2.4, (face,)).crop
    assert crop.x - crop.width / 2 <= face.x1
    assert crop.x + crop.width / 2 >= face.x2


def test_a_panorama_with_people_from_side_to_side_stays_whole():
    print_ = _large_print(2.4, (_face(0.08, 0.5), _face(0.92, 0.5)))
    assert print_.crop.width == 1
    assert print_.width / print_.height == pytest.approx(2.4)


@pytest.mark.parametrize("aspect", [0.75, 4 / 3, 1.5])
def test_any_other_photo_is_whole_on_the_large_print(aspect):
    print_ = _large_print(aspect)
    assert (print_.crop.width, print_.crop.height) == (1, 1)
    assert print_.width / print_.height == pytest.approx(aspect)


@pytest.mark.parametrize("kind", KINDS)
def test_a_larger_film_shows_the_same_larger(kind):
    small = _scene(kind)
    large = enlarged(small, 2)
    for t in (0.5, 2.0, 3.5):
        for a, b in zip(small.at(t).poses, large.at(t).poses, strict=True):
            assert (b.x, b.y, b.width) == pytest.approx((2 * a.x, 2 * a.y, 2 * a.width))
            assert (b.angle, b.crop) == (a.angle, a.crop)


@pytest.mark.parametrize("kind", KINDS)
def test_no_frame_has_an_empty_place_or_a_black_one(kind):
    """The pictures are mid-toned and there is a blur behind them, so nothing is near black."""
    rng = np.random.default_rng(3)
    count = MAKES[kind][1]
    colours = [tuple(int(v) for v in rng.integers(90, 200, 3)) for _ in range(count)]
    pictures = [np.full((400, 300, 3), colour, np.uint8) for colour in colours]
    canvas = (270, 480)
    rows = [ScenePicture(0.75, key=f"p{n}") for n in range(count)]
    scene = enlarged(_scene(kind, rows=rows), 0.25)
    grounds = [blurred_canvas(pictures[ground.index], canvas) for ground in scene.grounds]
    painter = GroupPainter(canvas, pictures, grounds)
    for t in np.arange(0.0, _seconds(kind), 0.35):
        assert painter.frame(scene.at(float(t))).min() >= 90 * 0.45
