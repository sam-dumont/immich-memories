"""Where the pupils of a face are, on the public test library."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.photos.face_detector import FaceDetector
from immich_memories.photos.face_eyes import EyeFinder, SeenEyes

_LIBRARY = Path(__file__).parent / "e2e" / "fixtures" / "library"


def _picture(name: str) -> np.ndarray:
    picture = cv2.imread(str(_LIBRARY / name))
    assert picture is not None
    return picture


def _box(picture: np.ndarray) -> tuple[float, float, float, float]:
    rows, columns = picture.shape[:2]
    face = FaceDetector().faces(picture)[0]
    return face.left / columns, face.top / rows, face.right / columns, face.bottom / rows


def _places(picture: np.ndarray, seen: SeenEyes) -> np.ndarray:
    return np.array([seen.left, seen.right]) * picture.shape[1::-1]


def _middle(box: tuple[float, float, float, float], picture: np.ndarray) -> tuple[slice, slice]:
    rows, columns = picture.shape[:2]
    left, top, right, bottom = box
    return slice(int(top * rows), int(bottom * rows)), slice(
        int(left * columns), int(right * columns)
    )


def _drawn(eyes: tuple[tuple[int, int], tuple[int, int]], picture: np.ndarray) -> np.ndarray:
    """The picture with a dark round pupil on a white eye at these places."""
    drawn = picture.copy()
    for eye in eyes:
        cv2.ellipse(drawn, eye, (15, 8), 0, 0, 360, (235, 235, 235), -1, cv2.LINE_AA)
        cv2.circle(drawn, eye, 6, (20, 20, 20), -1, cv2.LINE_AA)
    return drawn


@pytest.fixture(scope="module")
def finder() -> EyeFinder:
    return EyeFinder()


def test_the_middle_of_the_pupil_is_found_and_not_only_the_eye(finder: EyeFinder):
    picture = _picture("cast-0701-remy-in-the-grass.jpg")
    picture = cv2.resize(picture, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    box = _box(picture)
    left, right = np.round(FaceDetector().faces(picture)[0].eyes).astype(int).tolist()
    # Both a little to one side of where the detector has them: somebody who looks away.
    eyes = ((left[0] + 7, left[1]), (right[0] + 7, right[1]))
    drawn = _drawn(eyes, picture)
    seen = finder.eyes(drawn, box)
    assert seen is not None
    assert _places(drawn, seen) == pytest.approx(np.array(eyes), abs=0.05 * seen.apart)
    assert seen.dark > 0.7


@pytest.mark.parametrize(
    ("skin", "shine"), [(200, 250), (120, 210), (45, 160)], ids=["light", "medium", "dark"]
)
def test_the_pupil_is_found_on_skin_of_any_tone_and_not_a_lid_that_shines(
    finder: EyeFinder, skin: int, shine: int
):
    """A lid with a shine around it has sharper edges than a pupil on dark skin. It is as light as
    the skin, and that is what tells them apart."""
    picture = _picture("cast-0701-remy-in-the-grass.jpg")
    picture = cv2.resize(picture, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    box = _box(picture)
    eyes = np.round(FaceDetector().faces(picture)[0].eyes).astype(int).tolist()
    toned = np.clip(picture * (skin / picture[_middle(box, picture)].mean()), 0, 255)
    drawn = toned.astype(np.uint8)
    for x, y in eyes:
        cv2.ellipse(drawn, (x, y), (20, 18), 0, 0, 360, (skin,) * 3, -1, cv2.LINE_AA)
        cv2.circle(drawn, (x, y + 2), 6, (12, 12, 12), -1, cv2.LINE_AA)
        cv2.circle(drawn, (x, y - 11), 7, (shine,) * 3, 2, cv2.LINE_AA)

    seen = finder.eyes(drawn, box)

    assert seen is not None
    places = np.array(eyes) + (0, 2)
    assert _places(drawn, seen) == pytest.approx(places, abs=0.05 * seen.apart)


def test_one_wild_reading_of_the_detector_leaves_the_eyes_settled():
    """The detector misses more often on dark skin; the middle of its readings stays the same."""

    class OneWildReading(EyeFinder):
        reads = 0

        def _read(self, *args, **kwargs):
            self.reads += 1
            points = super()._read(*args, **kwargs)
            assert points is not None
            return points + 0.5 * np.ptp(points[:2, 0]) if self.reads == 5 else points

    picture = _picture("cast-0711-kit-and-the-lollipop.jpg")
    plain, wild = (one.eyes(picture, _box(picture)) for one in (EyeFinder(), OneWildReading()))

    assert plain is not None and wild is not None
    assert plain.settled and wild.settled
    assert _places(picture, wild) == pytest.approx(_places(picture, plain), abs=0.03 * plain.apart)


def test_the_same_face_turned_mirrored_and_larger_has_its_eyes_at_the_same_places(
    finder: EyeFinder,
):
    picture = _picture("cast-0701-charlie-laughing-at-somethin.jpg")
    rows, columns = picture.shape[:2]
    left, top, right, bottom = _box(picture)
    seen = finder.eyes(picture, (left, top, right, bottom))
    mirrored = finder.eyes(cv2.flip(picture, 1), (1 - right, top, 1 - left, bottom))
    large = finder.eyes(cv2.resize(picture, None, fx=2, fy=2), (left, top, right, bottom))
    assert seen is not None and mirrored is not None and large is not None
    back = [(1 - x, y) for x, y in (mirrored.right, mirrored.left)]
    near = 0.06 * seen.apart / min(rows, columns)
    assert np.array(back) == pytest.approx(np.array([seen.left, seen.right]), abs=near)
    assert np.array([large.left, large.right]) == pytest.approx(
        np.array([seen.left, seen.right]), abs=near
    )
    turned = cv2.warpAffine(
        picture,
        cv2.getRotationMatrix2D((columns / 2, rows / 2), 12, 1),
        (columns, rows),
        borderMode=cv2.BORDER_REPLICATE,
    )
    leaning = finder.eyes(turned, _box(turned))
    assert leaning is not None
    assert math.isclose(seen.leans - leaning.leans, 12, abs_tol=3)


def test_a_dark_picture_of_a_face_is_a_dark_face(finder: EyeFinder):
    picture = _picture("cast-0701-remy-in-the-grass.jpg")
    light, dark = (finder.eyes(one, _box(picture)) for one in (picture, picture // 2))
    assert light is not None and dark is not None
    assert dark.light == pytest.approx(light.light / 2, rel=0.1)


def test_no_face_in_the_box_has_no_eyes(finder: EyeFinder):
    assert finder.eyes(_picture("birthday-cake.jpg"), (0.3, 0.3, 0.6, 0.6)) is None


def test_eyes_that_look_down_are_flatter_than_open_ones(finder: EyeFinder):
    def opened(name: str) -> float:
        picture = _picture(name)
        seen = finder.eyes(picture, _box(picture))
        assert seen is not None
        return seen.open

    down = ("cast-0701-kit-lining-up-the-chocolate.jpg", "cast-0710-kit-reading-on-the-rug.jpg")
    ahead = ("cast-0711-kit-and-the-lollipop.jpg", "cast-0711-kit-with-the-braid.jpg")
    assert max(map(opened, down)) < 0.7 * min(map(opened, ahead))


def test_light_reflected_in_a_pupil_leaves_it_as_dark_as_it_is(finder: EyeFinder):
    # In a photo as large as a preview, the first has a grey window in each pupil. A face counts as
    # clear from 0.8 of what is usual for the person (`face_series`).
    lit, plain = (
        cv2.resize(_picture(name), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        for name in ("cast-0710-kit-grinning.jpg", "cast-0711-kit-and-the-lollipop.jpg")
    )

    seen, beside = finder.eyes(lit, _box(lit)), finder.eyes(plain, _box(plain))

    assert seen is not None and beside is not None
    assert seen.dark > 0.8 * beside.dark
