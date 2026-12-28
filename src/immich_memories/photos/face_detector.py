"""Finds faces on a picture or a video frame, with where the eyes and the nose are.

YuNet through OpenCV: 233 KB in the package, a few milliseconds a picture on any processor. Immich
says who is on a photo; this is for what it doesn't say, such as the eyes, or a face on a frame in
the middle of a video. It does not know who anybody is.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

__all__ = ["FaceDetector", "SeenFace"]

_MODEL = Path(__file__).parent / "bundled_models" / "face_detection_yunet_2023mar.onnx"
# Two boxes that share more than this are one face.
_SAME = 0.3
_MOST = 5000


@dataclass(frozen=True, slots=True)
class SeenFace:
    """A face in pixels of the picture it was found on. A box may reach over the picture's edge.

    The eyes are in the order they have on the picture, the left one first, however the head is
    turned.
    """

    left: float
    top: float
    right: float
    bottom: float
    # How sure the model is, from 0 to 1.
    sure: float
    eyes: tuple[tuple[float, float], tuple[float, float]]
    nose: tuple[float, float]

    @property
    def area(self) -> float:
        return (self.right - self.left) * (self.bottom - self.top)


class FaceDetector:
    """Keeps the model open: one instance is enough for a film, and for several threads.

    Raises `FileNotFoundError` without the model file, and `cv2.error` where OpenCV can't open it.
    """

    def __init__(self, sure: float = 0.6) -> None:
        if not _MODEL.is_file():
            raise FileNotFoundError(f"The face detector's model is missing: {_MODEL.name}")
        said = cv2.utils.logging.getLogLevel()
        # OpenCV warns that its new engine picks the processor by itself, which is what we want.
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        try:
            self._net = cv2.FaceDetectorYN.create(str(_MODEL), "", (320, 320), sure, _SAME, _MOST)
        finally:
            cv2.utils.logging.setLogLevel(said)
        self._lock = threading.Lock()

    def faces(self, picture: np.ndarray, longest: int = 640) -> list[SeenFace]:
        """The faces on an 8-bit BGR picture, the largest first.

        It is read at most this many pixels long. The model is made for faces of 10 to 300 pixels:
        a longer picture finds smaller faces, and takes more time.
        """
        rows, columns = picture.shape[:2]
        by = min(1.0, longest / max(rows, columns))
        if by < 1:
            size = (max(1, round(columns * by)), max(1, round(rows * by)))
            picture = cv2.resize(picture, size, interpolation=cv2.INTER_AREA)
        with self._lock:
            self._net.setInputSize((picture.shape[1], picture.shape[0]))
            found = self._net.detect(picture)[1]
        if found is None:
            return []
        faces = [_face(row, by) for row in found]
        return sorted(faces, key=lambda face: -face.area)


def _face(row: np.ndarray, by: float) -> SeenFace:
    x, y, width, height = (row[:4] / by).tolist()
    points = [(float(a), float(b)) for a, b in row[4:10].reshape(3, 2) / by]
    one, other = sorted(points[:2])
    return SeenFace(
        left=x,
        top=y,
        right=x + width,
        bottom=y + height,
        sure=float(row[14]),
        eyes=(one, other),
        nose=points[2],
    )
