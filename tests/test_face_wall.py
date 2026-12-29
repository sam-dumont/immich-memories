"""A wall of one person's face: every place shows their head from near, whole, and nobody cut."""

from __future__ import annotations

import random

import pytest

from immich_memories.analysis.dynamic.group_times import group_times
from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.photos.ken_burns_moves import FilmSubject, whole_head
from immich_memories.processing.group_grids import UPRIGHT, WALL, frame_of, grids
from immich_memories.processing.group_photo import moving
from immich_memories.processing.group_scene import (
    MOST_ENLARGED,
    GroupMoments,
    ScenePicture,
    crop_to,
    crop_to_head,
    full_screen,
    holds,
)
from immich_memories.processing.group_wall import HEADS, wall

CANVASES = {"upright": (1080, 1920), "wide": (1920, 1080), "square": (1080, 1080)}
PLACE = 270 / 384
BEAT = 0.6


def _face(x: float, y: float, wide: float, shape: float = 0.75) -> FaceBox:
    """A face this wide around a point, a third higher than wide on a photo of this shape."""
    high = wide * shape * 4 / 3
    return FaceBox(x - wide / 2, y - high / 2, x + wide / 2, y + high / 2, named=True)


def _box(face: FaceBox) -> list[float]:
    return [face.x1, face.y1, face.x2, face.y2]


@pytest.mark.parametrize("shape", [0.56, 0.75, 1.0, 4 / 3, 16 / 9])
@pytest.mark.parametrize("wide", [0.08, 0.2, 0.35])
def test_a_place_shows_the_head_from_near_wherever_it_is_on_the_photo(shape, wide):
    for x, y in ((0.5, 0.5), (0.3, 0.4), (0.7, 0.6)):
        face = _face(x, y, wide, shape)
        picture = ScenePicture(shape, (face,), pixels=4000)

        crop = crop_to_head(picture, face, PLACE, 270)

        assert crop is not None and holds(crop, whole_head(face))
        assert crop.width * shape / crop.height == pytest.approx(PLACE)
        shown, largest = crop.within(face), crop_to(picture, PLACE)
        # Nearer than an ordinary place, unless the head already takes all of that.
        assert largest is not None and crop.width <= largest.width + 1e-9
        if wide < 0.3 and shape < 1:
            assert 0.5 < shown.x2 - shown.x1 < 0.65


def test_heads_of_unlike_sizes_stand_alike_in_their_places():
    shown = []
    for wide in (0.06, 0.12, 0.24):
        face = _face(0.5, 0.45, wide)
        crop = crop_to_head(ScenePicture(0.75, (face,), pixels=8000), face, PLACE, 270)
        assert crop is not None
        shown.append(_box(crop.within(face)))

    for box in shown[1:]:
        assert box == pytest.approx(shown[0], abs=1e-6)


def test_a_small_face_is_seen_from_further_off_and_never_enlarged_too_much():
    face = _face(0.5, 0.5, 0.05)
    crop = crop_to_head(ScenePicture(0.75, (face,), pixels=1000), face, PLACE, 270)

    assert crop is not None
    assert 270 / (crop.width * 1000) == pytest.approx(MOST_ENLARGED)


def test_somebody_beside_them_is_never_cut():
    """Cheek to cheek the place shows both, and somebody far off stays out of it."""
    face, beside, far = _face(0.4, 0.5, 0.2), _face(0.6, 0.5, 0.2), _face(0.9, 0.5, 0.15)

    both = crop_to_head(ScenePicture(1.5, (face, beside), pixels=4000), face, PLACE, 270)
    alone = crop_to_head(ScenePicture(0.75, (face, far), pixels=4000), face, PLACE, 270)

    assert both is None or all(holds(both, one) for one in (face, beside))
    assert alone is not None and alone.within(far).area == 0


@pytest.mark.parametrize("film", CANVASES)
@pytest.mark.parametrize("number", range(4))
def test_the_wall_opens_on_its_photo_and_closes_in_on_every_face(film, number):
    canvas, rng = CANVASES[film], random.Random(number)
    count = grids(WALL, frame_of(canvas), UPRIGHT)[-1].pictures
    faces = [_face(rng.uniform(0.35, 0.65), rng.uniform(0.35, 0.6), 0.15) for _ in range(count)]
    rows = [ScenePicture(0.75, (f,), key=f"photo-{n}", pixels=3000) for n, f in enumerate(faces)]
    heads = {row.key: _box(face) for row, face in zip(rows, faces, strict=True)}
    photo = moving(
        full_screen(0, rows[0].key, rows[0], canvas),
        rows[0],
        PictureFaces(rows[0].faces),
        FilmSubject.PERSON,
    )
    times = group_times(WALL, count)
    moments = GroupMoments(
        tuple(sorted({at * BEAT for at in times.comes if at is not None})),
        None,
        times.comfortable * BEAT,
        0.0,
    )

    def made(look: dict):
        return wall(canvas, rows, moments, {"seed": number} | look, photo, UPRIGHT)

    near, ordinary = made({HEADS: heads}), made({})

    # It starts as every wall does, on the photo as the film shows it.
    for at in (0.0, 0.5, near.alone[1]):
        assert near.at(at) == ordinary.at(at)
    assert len(near.places) == count
    for place, face, usual in zip(near.places, faces, ordinary.places, strict=True):
        assert holds(place.crop, whole_head(face))
        assert place.crop.width < usual.crop.width
        assert (place.x, place.y, place.width) == (usual.x, usual.y, usual.width)
    # Its own photo gets there without a jump.
    seen = [
        next(pose.crop.width for pose in near.at(n / 30).poses if pose.index == 0)
        for n in range(int(moments.seconds * 30))
    ]
    assert max(abs(a - b) for a, b in zip(seen, seen[1:], strict=False)) < 0.06


def test_a_picture_nobody_marked_a_head_on_has_an_ordinary_place():
    canvas = CANVASES["upright"]
    faces = [_face(0.5, 0.45, 0.15)] * 12
    rows = [ScenePicture(0.75, (f,), key=f"photo-{n}", pixels=3000) for n, f in enumerate(faces)]
    photo = full_screen(0, rows[0].key, rows[0], canvas)
    look = {"seed": 1, HEADS: {"photo-1": _box(faces[1])}}
    moments = GroupMoments((1.2, 3.0), None, 6.6, 0.0)

    places = wall(canvas, rows, moments, look, photo, UPRIGHT).places

    assert places[1].crop.width < places[2].crop.width == places[3].crop.width
