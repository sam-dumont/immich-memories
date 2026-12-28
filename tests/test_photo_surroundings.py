"""A crop weighs what is around the people: a wall is cheap to lose, what a photo is about isn't."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.analysis.facts.framing_target import PictureFaces, Surroundings, picture_faces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.generate_heads import FilmHeads
from immich_memories.photos.filled_look import filled_framing
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.photos.surroundings import surroundings
from tests.test_found_heads import LEFT, Library, _film, _finder, _painted

UPRIGHT = (1080, 1920)


def _seen(*places: float, columns: int = 24) -> Surroundings:
    """Something to see in these places from left to right, as much in each."""
    across = [0.0] * columns
    for place in places:
        across[int(place * columns)] = 1 / len(places)
    return Surroundings(tuple(across))


def _window(*faces: FaceBox, seen: Surroundings, picture=(6000, 4000)):
    framing = filled_framing(
        "a-still", PictureFaces(faces, surroundings=seen), FilmSubject.OTHER, picture, UPRIGHT,
        fps=30, duration=3.5,
    )  # fmt: skip
    return framing.window


def _face(left: float, wide: float = 0.05) -> FaceBox:
    return FaceBox(left, 0.2, left + wide, 0.2 + wide * 1.8, named=False)


@pytest.mark.parametrize("place", [0.1, 0.9])
def test_a_photo_with_nobody_in_it_is_cropped_to_what_there_is_to_see(place):
    window = _window(seen=_seen(place))

    assert window.width == pytest.approx(0.375)
    assert window.left < place < window.left + window.width


def test_a_wall_beside_somebody_costs_no_band_and_a_table_does():
    child = _face(0.15)

    wall, table = _window(child, seen=_seen(0.17)), _window(child, seen=_seen(0.7))

    assert wall.width == pytest.approx(0.375)
    assert table.left <= 0.15 and table.left + table.width > 0.7


@pytest.mark.parametrize(("beside", "fills"), [(0.3, True), (0.7, False)])
def test_losing_a_little_is_cheap_and_losing_most_is_not(beside, fills):
    """A part of what there is to see is just past the edge of a crop that fills the screen."""
    seen = [0.0] * 40
    seen[4], seen[31] = 1 - beside, beside

    window = _window(_face(0.0, wide=0.1), seen=Surroundings(tuple(seen)), picture=(3024, 4032))

    assert (window.width == pytest.approx(0.75)) is fills
    assert (window.left + window.width > 0.79) is not fills


def test_nothing_there_is_to_see_is_worth_part_of_a_face():
    far, near = _face(0.02, wide=0.03), _face(0.4, wide=0.045)

    window = _window(far, near, seen=_seen(0.9))

    assert window.left <= 0.02 and window.left + window.width >= 0.445


def test_somebody_less_important_is_never_cut_to_fill_the_screen():
    """As large as half the largest face: worth less, and still a face the edge must not cross."""
    large, small = _face(0.3, wide=0.06), _face(0.655, wide=0.042)

    window = _window(large, small, seen=Surroundings())

    assert window.left <= 0.3 and window.left + window.width >= 0.697


def test_what_is_usual_in_a_photo_says_nothing_and_the_rest_says_where_it_is():
    features = np.zeros((4, 8, 2))
    features[..., 0] = 1
    features[2, 6] = 0, 1

    seen = surroundings(features)

    assert seen.across == pytest.approx([0, 0, 0, 0, 0, 0, 1, 0])
    assert seen.down == pytest.approx([0, 0, 1, 0])


def test_a_photo_that_is_the_same_all_over_counts_the_same_all_over():
    features = np.zeros((4, 8, 2))
    features[..., 0] = 1

    assert surroundings(features) == Surroundings()


def test_a_film_that_can_not_teach_what_a_head_is_still_says_what_there_is_to_see():
    seen = _finder(4).look("a", lambda: _painted(LEFT), [])

    assert seen.heads is None
    assert np.argmax(seen.surroundings.across) / len(seen.surroundings.across) < 0.25


@pytest.mark.parametrize("photos", [2, 8])
def test_the_crop_is_told_what_there_is_to_see(tmp_path, monkeypatch, photos):
    """With enough faces in the film to look for heads, and without."""
    params = _film(tmp_path, monkeypatch, Library(), encoder=True)
    params.clips = params.clips[-photos:]
    asset = params.clips[-1].asset

    seen = FilmHeads().on(asset, params)

    known = picture_faces(seen, ())
    assert known.surroundings != Surroundings() and len(known.faces) == (2 if photos == 8 else 1)
    assert seen.id == asset.id and seen.model_copy().surroundings == known.surroundings


def test_nobody_known_and_no_way_to_look_leaves_the_photo_whole(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(fails={"photo-9"}), encoder=True)
    params.clips = params.clips[-2:]

    assert FilmHeads().on(params.clips[-1].asset, params) is None


def test_without_the_picture_model_every_part_counts_the_same(tmp_path, monkeypatch):
    params = _film(tmp_path, monkeypatch, Library(), encoder=False)

    seen = FilmHeads().on(params.clips[-1].asset, params)

    assert picture_faces(seen, ()).surroundings == Surroundings()


def test_a_grey_photo_can_be_read():
    grey = cv2.cvtColor(np.full((640, 960), 120, np.uint8), cv2.COLOR_GRAY2BGR)

    assert _finder(6).look("a", lambda: grey, []).surroundings == Surroundings()
