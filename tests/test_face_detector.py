"""The face detector in the package, on the public test library."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.photos import face_detector
from immich_memories.photos.face_detector import FaceDetector

_LIBRARY = Path(__file__).parent / "e2e" / "fixtures" / "library"


def _picture(name: str) -> np.ndarray:
    picture = cv2.imread(str(_LIBRARY / name))
    assert picture is not None
    return picture


@pytest.fixture(scope="module")
def detector() -> FaceDetector:
    return FaceDetector()


def test_every_face_is_found_with_its_eyes_and_nose_in_place(detector: FaceDetector):
    picture = _picture("cast-0708-alex-and-mo-pulling-faces.jpg")
    faces = detector.faces(picture)
    assert len(faces) == 2
    assert faces[0].area >= faces[1].area
    for face in faces:
        assert face.sure > 0.8
        (left, left_down), (right, right_down) = face.eyes
        assert face.left < left < face.nose[0] < right < face.right
        assert face.top < max(left_down, right_down) < face.nose[1] < face.bottom


def test_a_large_picture_is_read_small_and_answered_in_its_own_pixels(detector: FaceDetector):
    picture = _picture("cast-0701-charlie-laughing-at-somethin.jpg")
    large = cv2.resize(picture, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    (here,), (there,) = detector.faces(picture), detector.faces(large, longest=500)
    assert np.array(there.eyes) / 4 == pytest.approx(np.array(here.eyes), abs=3)
    assert there.right / 4 == pytest.approx(here.right, abs=6)


def test_an_upside_down_head_still_has_its_eyes_from_left_to_right(detector: FaceDetector):
    picture = _picture("cast-0701-charlie-laughing-at-somethin.jpg")
    for face in detector.faces(cv2.rotate(picture, cv2.ROTATE_180)):
        assert face.eyes[0][0] <= face.eyes[1][0]


def test_a_picture_without_anybody_has_no_face(detector: FaceDetector):
    assert detector.faces(_picture("birthday-cake.jpg")) == []
    assert detector.faces(np.zeros((48, 64, 3), np.uint8)) == []


def test_an_install_without_the_model_file_says_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(face_detector, "_MODEL", tmp_path / "gone.onnx")
    with pytest.raises(FileNotFoundError, match=r"gone\.onnx"):
        FaceDetector()
