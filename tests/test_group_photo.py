"""The photo of a group moves from its first frame to its last as any photo of the film does, and
nothing jumps where the group takes it over or gives it back."""

from __future__ import annotations

import math
from itertools import pairwise

import pytest

from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.processing.group_carousel import carousel
from immich_memories.processing.group_cloud import cloud
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    LARGE,
    MOSAIC,
    WALL,
    WIDE,
)
from immich_memories.processing.group_large import large_and_small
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

CANVASES = {"upright": (1080, 1920), "wide": (1920, 1080), "square": (1080, 1080)}
BEAT = 0.6
FRAME = 1 / 30
LAYOUTS = {
    WALL: (wall, 16),
    MOSAIC: (mosaic, 9),
    CAROUSEL: (carousel, 6),
    CLOUD: (cloud, 8),
    LARGE: (large_and_small, 5),
}
# These hand the screen over from the photo to the group, or back, without a cut.
SHAPES = {"upright": 0.75, "wide": 4 / 3, "square": 4 / 3}
HAND_OVER = [WALL, MOSAIC, CAROUSEL, CLOUD, LARGE]
FACE = (FaceBox(0.4, 0.3, 0.55, 0.42, named=False),)
FACES = {
    "nobody": (),
    "a face": FACE,
    "two faces": (*FACE, FaceBox(0.6, 0.32, 0.7, 0.4, named=False)),
}


def _photo(
    key: str, faces: tuple[FaceBox, ...] = (), film: str = "upright"
) -> tuple[MainPicture, ScenePicture]:
    picture = ScenePicture(SHAPES[film], faces)
    whole = full_screen(0, key, picture, CANVASES[film])
    return moving(whole, picture, PictureFaces(faces, frozenset()), FilmSubject.OTHER), picture


def _scene(
    kind: str,
    key: str,
    faces: tuple[FaceBox, ...] = (),
    film: str = "upright",
    seed: int = 3,
) -> tuple[Scene, float]:
    make, count = LAYOUTS[kind]
    photo, picture = _photo(key, faces, film)
    rows = [picture, *[ScenePicture(SHAPES[film])] * (count - 1)]
    cells = {"cells": WIDE} if kind in (WALL, MOSAIC) and film != "upright" else {}
    times = group_times(kind, count)
    moments = GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        None if times.leaves is None else times.leaves * BEAT,
        times.comfortable * BEAT,
        times.photo * BEAT,
    )
    look = {"seed": seed, "way": 1, "tilt": 4}
    return make(CANVASES[film], rows, moments, look, photo, **cells), moments.seconds


def _alone(kind: str, scene: Scene, seconds: float) -> list[tuple[float, float]]:
    """When the photo has the screen to itself: a cloud's at both its ends."""
    start, end = scene.alone
    opens = [(0.0, scene.out.start)] if kind == CLOUD else []
    return [*opens, (start, min(end, seconds))]


def _on_screen(moment: Moment, film: str = "upright") -> tuple[float, float, float]:
    """What the screen shows of the group's photo: the middle of it, and how much across, in
    shares of the picture."""
    if moment.alone >= 1:
        pose = moment.photo
    else:
        pose = [pose for pose in moment.poses if pose.index == 0][-1]
    width, height = CANVASES[film]
    across, down = pose.crop.width / pose.width, pose.crop.height / pose.height
    return (
        pose.crop.x + (width / 2 - pose.x) * across,
        pose.crop.y + (height / 2 - pose.y) * down,
        width * across,
    )


def _pixels(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    """The most any point at the edge of the screen moves between two views, about in pixels."""
    middle = max(abs(a[0] - b[0]), abs(a[1] - b[1]))
    return (middle + abs(a[2] - b[2]) / 2) / min(a[2], b[2]) * 1080


@pytest.mark.parametrize("faces", FACES.values(), ids=FACES)
@pytest.mark.parametrize("key", ["one", "two", "three", "four", "five", "six"])
@pytest.mark.parametrize("kind", LAYOUTS)
@pytest.mark.parametrize("film", CANVASES)
def test_the_photo_moves_in_every_tenth_of_its_time_alone(film, kind, key, faces):
    scene, seconds = _scene(kind, key, faces, film)
    for start, end in _alone(kind, scene, seconds):
        views = [
            _on_screen(scene.at(start + (end - FRAME - start) * n / 10), film) for n in range(11)
        ]
        for a, b in pairwise(views):
            assert _pixels(a, b) > 0.7


@pytest.mark.parametrize("faces", FACES.values(), ids=FACES)
@pytest.mark.parametrize("key", ["one", "two", "three", "four", "five", "six"])
@pytest.mark.parametrize("kind", HAND_OVER)
@pytest.mark.parametrize("film", CANVASES)
def test_the_group_takes_the_photo_over_and_gives_it_back_where_it_is(film, kind, key, faces):
    scene, seconds = _scene(kind, key, faces, film)
    for at in {at for window in _alone(kind, scene, seconds) for at in window} - {0.0, seconds}:
        before, after = _on_screen(scene.at(at - 1e-6), film), _on_screen(scene.at(at + 1e-6), film)
        # The large one starts a hair larger than the screen, which hides its edge.
        assert before == pytest.approx(after, abs=4e-3 if kind == LARGE else 1e-4)


@pytest.mark.parametrize("film", CANVASES)
def test_the_small_ones_never_go_past_their_place_and_back(film):
    for seed in range(12):
        scene, seconds = _scene(LARGE, "one", film=film, seed=seed)
        places = scene.places
        seen: dict[int, list[tuple[float, float]]] = {}
        for n in range(math.floor(seconds / FRAME)):
            for pose in scene.at(n * FRAME).poses:
                if pose.index:
                    way = (pose.x - places[pose.index].x, pose.y - places[pose.index].y)
                    seen.setdefault(pose.index, []).append(way)
        assert seen
        for index, ways in seen.items():
            rests = next(n for n, way in enumerate(ways) if math.hypot(*way) < 0.5)
            left = [math.hypot(*way) for way in ways]
            assert all(b <= a + 1e-6 for a, b in pairwise(left[: rests + 1])), index
            assert max(left[rests:]) < 0.5


def test_the_same_photo_moves_the_same_and_others_differently():
    looks = [
        [_photo(key)[0].alone(t, 4.0) for t in (0.0, 1.0, 2.0, 3.0)]
        for key in ("one", "one", "two", "three")
    ]
    assert looks[0] == looks[1]
    assert looks[1] != looks[2] != looks[3] != looks[1]


@pytest.mark.parametrize("kind", [WALL, MOSAIC, CAROUSEL, CLOUD, LARGE])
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
