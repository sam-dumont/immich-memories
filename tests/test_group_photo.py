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
    INSET,
    LARGE,
    MOSAIC,
    STACK,
    STILLS,
    WALL,
    WIDE,
)
from immich_memories.processing.group_in_turn import quick_stills
from immich_memories.processing.group_inset import inset_run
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
from immich_memories.processing.group_stack import stack
from immich_memories.processing.group_wall import wall

CANVASES = {"upright": (1080, 1920), "wide": (1920, 1080), "square": (1080, 1080)}
BEAT = 0.6
FRAME = 1 / 30
LAYOUTS = {
    WALL: (wall, 16),
    MOSAIC: (mosaic, 9),
    CAROUSEL: (carousel, 6),
    STACK: (stack, 7),
    CLOUD: (cloud, 8),
    LARGE: (large_and_small, 5),
    STILLS: (quick_stills, 5),
    INSET: (inset_run, 4),
}
# These hand the screen over from the photo to the group, or back, without a cut.
SHAPES = {"upright": 0.75, "wide": 4 / 3, "square": 4 / 3}
HAND_OVER = [WALL, MOSAIC, CAROUSEL, CLOUD, LARGE, STACK]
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
    if kind == INSET:
        # It moves on behind the others as well.
        return [(0.0, seconds)]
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
    if film == "square" and kind == INSET:
        pytest.skip("A square film has no inset run")
    if film == "wide" and kind == INSET and len(faces) > 1:
        pytest.skip("Beside these two there is no room for another picture")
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


def _nearer(still: MainPicture, lasts: float) -> list[float]:
    """How much nearer a quick still is seen from one frame to the next."""
    sizes = [still.alone(n * FRAME, lasts).crop.width for n in range(math.floor(lasts / FRAME) + 1)]
    return [a / b - 1 for a, b in pairwise(sizes)]


def test_a_quick_still_has_one_even_move_until_the_next():
    """A quick zoom as it came in, on top of the slow one, looked as if it bounced."""
    ways = set()
    for key in ("one", "two", "three"):
        for seed in range(6):
            scene, seconds = _scene(STILLS, key, seed=seed)
            starts = [turn.starts for turn in scene.turns]
            for number, (start, end) in enumerate(pairwise([*starts, seconds])):
                shown = [scene.at(start + (end - FRAME - start) * n / 10) for n in range(11)]
                poses = [pose for moment in shown for pose in moment.poses]
                assert {pose.index for pose in poses} == {number}
                # Nothing but the move of the still itself: it always fills the same screen.
                assert len({(pose.width, pose.height) for pose in poses}) == 1
                turn = scene.turns[number]
                moves = _nearer(turn.photo, turn.lasts)
                assert max(moves) == pytest.approx(min(moves), rel=0.05)
                assert max(map(abs, moves)) < 0.002
                ways.add(moves[0] > 0)
    assert ways == {True, False}


@pytest.mark.parametrize("film", CANVASES)
@pytest.mark.parametrize("kind", [LARGE, INSET])
def test_nothing_goes_past_its_place_and_back(kind, film):
    if film == "square" and kind == INSET:
        pytest.skip("A square film has no inset run")
    for seed in range(12):
        scene, seconds = _scene(kind, "one", film=film, seed=seed)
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
            if kind == LARGE:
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
