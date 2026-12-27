"""The photo of a group moves from its first frame to its last as any photo of the film does, and
nothing jumps where the group takes it over or gives it back."""

from __future__ import annotations

from itertools import pairwise

import pytest

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.processing.group_grids import MOSAIC, WALL
from immich_memories.processing.group_mosaic import mosaic
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import (
    GroupMoments,
    MainPicture,
    Moment,
    Scene,
    ScenePicture,
    full_screen,
)
from immich_memories.processing.group_wall import wall

CANVAS = (720, 1280)
BEAT = 0.6
FRAME = 1 / 30
LAYOUTS = {
    WALL: (wall, 16, GroupMoments(tuple(BEAT * n for n in (2, 3, 4, 5)), None, 11 * BEAT)),
    MOSAIC: (mosaic, 9, GroupMoments((BEAT, 2 * BEAT, 3 * BEAT), 10 * BEAT, 13 * BEAT)),
}
FACE = (FaceBox(0.4, 0.3, 0.55, 0.42, named=False),)
FACES = {
    "nobody": (),
    "a face": FACE,
    "two faces": (*FACE, FaceBox(0.6, 0.5, 0.7, 0.6, named=False)),
}


def _photo(key: str, faces: tuple[FaceBox, ...] = ()) -> tuple[MainPicture, ScenePicture]:
    picture = ScenePicture(0.75, faces)
    whole = full_screen(0, key, picture, CANVAS)
    return moving(whole, picture, PictureFaces(faces, frozenset()), FilmSubject.OTHER), picture


def _scene(kind: str, key: str, faces: tuple[FaceBox, ...] = ()) -> tuple[Scene, float]:
    make, count, moments = LAYOUTS[kind]
    photo, picture = _photo(key, faces)
    rows = [picture, *[ScenePicture(0.75)] * (count - 1)]
    return make(CANVAS, rows, moments, {"seed": 3, "way": 1, "tilt": 8}, photo), moments.seconds


def _on_screen(moment: Moment) -> tuple[float, float, float]:
    """What the screen shows of the group's photo: the middle of it, and how much across, in
    shares of the picture."""
    pose = moment.photo if moment.alone >= 1 else None
    pose = pose or next(pose for pose in moment.poses if pose.index == 0)
    across, down = pose.crop.width / pose.width, pose.crop.height / pose.height
    return (
        pose.crop.x + (CANVAS[0] / 2 - pose.x) * across,
        pose.crop.y + (CANVAS[1] / 2 - pose.y) * down,
        CANVAS[0] * across,
    )


def _pixels(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    """The most any point at the edge of the screen moves between two views, about in pixels."""
    middle = max(abs(a[0] - b[0]), abs(a[1] - b[1]))
    return (middle + abs(a[2] - b[2]) / 2) / min(a[2], b[2]) * CANVAS[0]


@pytest.mark.parametrize("faces", FACES.values(), ids=FACES)
@pytest.mark.parametrize("key", ["one", "two", "three", "four", "five", "six"])
@pytest.mark.parametrize("kind", LAYOUTS)
def test_the_photo_moves_in_every_tenth_of_its_time_alone(kind, key, faces):
    scene, seconds = _scene(kind, key, faces)
    start, end = scene.alone
    end = min(end, seconds)
    views = [_on_screen(scene.at(start + (end - start) * n / 10)) for n in range(11)]
    for a, b in pairwise(views):
        assert _pixels(a, b) > 0.7


@pytest.mark.parametrize("faces", FACES.values(), ids=FACES)
@pytest.mark.parametrize("key", ["one", "two", "three", "four", "five", "six"])
@pytest.mark.parametrize("kind", LAYOUTS)
def test_the_group_takes_the_photo_over_and_gives_it_back_where_it_is(kind, key, faces):
    scene, _ = _scene(kind, key, faces)
    at = scene.alone[1] if kind == WALL else scene.alone[0]
    before, after = _on_screen(scene.at(at - 1e-6)), _on_screen(scene.at(at + 1e-6))
    assert before == pytest.approx(after, abs=1e-4)
    # Its pace doesn't break there either: no frame moves much more than the one before it.
    steps = [
        _pixels(_on_screen(scene.at(at + n * FRAME)), _on_screen(scene.at(at + (n + 1) * FRAME)))
        for n in range(-3, 3)
    ]
    assert all(abs(a - b) < 6 for a, b in pairwise(steps))


def test_the_same_photo_moves_the_same_and_others_differently():
    looks = [
        [_photo(key)[0].alone(t, 4.0) for t in (0.0, 1.0, 2.0, 3.0)]
        for key in ("one", "one", "two", "three")
    ]
    assert looks[0] == looks[1]
    assert looks[1] != looks[2] != looks[3] != looks[1]


@pytest.mark.parametrize("kind", LAYOUTS)
def test_the_finished_layout_has_all_of_its_photo(kind):
    scene, _ = _scene(kind, "one", FACE)
    still, _ = _scene(kind, "two", FACE)
    # Whatever move it had, it stands in its place as every other picture does.
    assert scene.places == still.places


def test_a_move_that_would_lose_a_face_stays_on_the_middle():
    wide = (FaceBox(0.13, 0.4, 0.25, 0.5, named=False), FaceBox(0.75, 0.4, 0.87, 0.5, named=False))
    for key in ("one", "two", "three", "four"):
        photo, _ = _photo(key, wide)
        for t in (0.0, 2.0, 4.0):
            shown = photo.alone(t, 4.0).crop
            assert all(shown.within(face).area > 0 for face in wide)
