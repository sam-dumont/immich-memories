"""Where the eyes of a face are, to the pupil.

The face detector is a tenth of the distance between them off, which shows when faces follow each
other in one place. So the face is read a few times, from nearer, from further and mirrored, and
then the pupil is looked for around the middle of those: the round dark thing that everything gets
lighter away from. On 21 people that is 4% off at the median. Where the pupils aren't where the
readings have the eyes, the place isn't `settled`: the head is turned away, or an eye is closed,
hidden or in deep shadow. One reading that is far off says nothing, their middle stays where it is.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from functools import cache

import cv2
import numpy as np

from immich_memories.photos.body_outlines import Box
from immich_memories.photos.face_detector import FaceDetector

__all__ = ["READ_WITH", "EyeFinder", "SeenEyes", "read_eyes", "written_eyes"]

# What saved readings were made with: another number for another detector or another way to look.
READ_WITH = "yunet-2023mar/4"

# The square the detector reads, and how many times as wide as the face the part of the photo in it is.
_SIDE = 320
_FIRST, _AGAIN = 2.0, (1.5, 1.8, 2.2, 2.7)
_SURE = 0.5
# How far a pupil may be from the middle of the readings, in distances between the eyes. Two eyes
# look the same way, so their pupils may not be further apart than that either.
_PUPIL = 0.14
# The square around one eye, in distances between the eyes, and in pixels.
_AROUND, _EYE = 0.56, 64
# A light spot smaller than this on that square is a window or a flash in the pupil.
_REFLECTION = 7
# The face without hair and chin, in distances between the eyes from the middle of them.
_FACE = ((-0.95, -0.55), (0.95, 1.45))


@dataclass(frozen=True, slots=True)
class SeenEyes:
    """The pupils in shares of the photo, the one on its left first.

    `settled` says whether the pupils are where the readings have the eyes. `apart` is how many
    pixels are between the pupils on the picture that was read, `turned` how far the nose is from
    the middle in that distance, and `leans` the angle in degrees. `dark` is how much darker the pupils are than what is around them:
    it is lower for dark glasses and some closed eyes. `open` is how high the dark spot at the pupil
    is for its width: a pupil is round, and the lashes of a closed eye are a flat line. Both also
    differ from one person to the next.
    `with_lights` is `dark` and `open` once more, with the lights that shine in the pupils left in:
    of two open eyes, the one without them is the clearer picture.
    `light` is the face's, from 0 to 1, `burnt` the share of it that is plain white, and `tint` its
    a and b in LAB.
    """

    left: tuple[float, float]
    right: tuple[float, float]
    settled: bool
    apart: float
    dark: float
    open: float
    with_lights: tuple[float, float]
    turned: float
    leans: float
    light: float
    burnt: float
    tint: tuple[float, float]


def written_eyes(eyes: SeenEyes | None) -> str:
    """The eyes as text, for the store; a face without them is kept as that."""
    return "" if eyes is None else json.dumps(asdict(eyes))


_PAIRS = ("left", "right", "with_lights", "tint")


def read_eyes(text: str) -> SeenEyes | None:
    if not text:
        return None
    row = json.loads(text)
    return SeenEyes(**row | {name: tuple(row[name]) for name in _PAIRS})


class EyeFinder:
    """Reads one face at a time, with one detector for all of them."""

    def __init__(self) -> None:
        self._detector = FaceDetector(sure=_SURE)

    def eyes(self, picture: np.ndarray, face: Box) -> SeenEyes | None:
        """The eyes of the face in this box, on a BGR picture; None where no face is found."""
        rows, columns = picture.shape[:2]
        left, top, right, bottom = np.array(face) * (columns, rows, columns, rows)
        middle = np.array([(left + right) / 2, (top + bottom) / 2])
        wide = max(right - left, bottom - top)
        first = self._read(picture, middle, wide * _FIRST, 0.0)
        if first is None:
            return None
        nearer, leans = 0.6 * first[:2].mean(0) + 0.4 * middle, _angle(first)
        readings = (
            self._read(picture, nearer, wide * size, leans, mirrored)
            for size in _AGAIN
            for mirrored in (False, True)
        )
        again = [one for one in readings if one is not None]
        about = np.median(again or [first], axis=0)
        eyes, nose, leans = about[:2], about[2], _angle(about)
        apart = max(1.0, float(np.linalg.norm(eyes[1] - eyes[0])))
        two = [_pupil(picture, eye, apart, leans) for eye in eyes]
        pupils = np.array([place for place, *_ in two])
        across = np.array([math.cos(leans), math.sin(leans)])
        light, burnt, tint = _light_of(picture, pupils.mean(0), apart, leans)
        (left_x, left_y), (right_x, right_y) = (pupils / (columns, rows)).tolist()
        return SeenEyes(
            left=(left_x, left_y),
            right=(right_x, right_y),
            settled=bool(again) and _agree(eyes, pupils, apart),
            apart=float(np.linalg.norm(pupils[1] - pupils[0])),
            dark=min(dark for _, (dark, _), _ in two),
            open=min(high for _, (_, high), _ in two),
            with_lights=(min(dark for *_, (dark, _) in two), min(high for *_, (_, high) in two)),
            turned=float((nose - eyes.mean(0)) @ across) / apart,
            leans=math.degrees(_angle(pupils)),
            light=light,
            burnt=burnt,
            tint=tint,
        )

    def _read(
        self,
        picture: np.ndarray,
        middle: np.ndarray,
        size: float,
        leans: float,
        mirrored: bool = False,
    ) -> np.ndarray | None:
        """The eyes, the left one first, and the nose of the face nearest to `middle`."""
        onto = _square(middle, size, leans, _SIDE, mirrored)
        shown = cv2.warpAffine(
            picture, onto, (_SIDE, _SIDE), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE
        )
        found = self._detector.faces(shown)
        if not found:
            return None
        nearest = min(
            found,
            key=lambda one: abs(one.left + one.right - _SIDE) + abs(one.top + one.bottom - _SIDE),
        )
        points = _back(np.array([*nearest.eyes, nearest.nose]), onto)
        return points[[1, 0, 2]] if points[0][0] > points[1][0] else points


def _agree(eyes: np.ndarray, pupils: np.ndarray, apart: float) -> bool:
    moved = (pupils - eyes) / apart
    return bool(
        np.linalg.norm(moved, axis=1).max() < _PUPIL
        and np.linalg.norm(moved[1] - moved[0]) < _PUPIL
    )


def _square(
    middle: np.ndarray, size: float, leans: float, side: int, mirrored: bool = False
) -> np.ndarray:
    """From the picture to an upright square around `middle` that shows `size` pixels of it."""
    cos, sin = math.cos(leans) * side / size, math.sin(leans) * side / size
    across, down = np.array([cos, sin]), np.array([-sin, cos])
    if mirrored:
        across = -across
    return np.array([[*across, side / 2 - across @ middle], [*down, side / 2 - down @ middle]])


def _back(points: np.ndarray, onto: np.ndarray) -> np.ndarray:
    return np.c_[points, np.ones(len(points))] @ cv2.invertAffineTransform(onto).T


def _angle(points: np.ndarray) -> float:
    x, y = points[1] - points[0]
    return math.atan2(y, x)


@cache
def _places() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where a pupil can be on the square around an eye, and how likely: rather in its middle."""
    down, across = np.mgrid[12 : _EYE - 12, 6 : _EYE - 6]
    away = (across - _EYE / 2) ** 2 + (down - _EYE / 2) ** 2
    return across, down, np.exp(-away / (2 * 13**2))


def _pupil(
    picture: np.ndarray, eye: np.ndarray, apart: float, leans: float
) -> tuple[np.ndarray, tuple[float, float], tuple[float, float]]:
    """The middle of the round dark thing near this eye, how dark it is beside the rest and how
    high for its width, and both again with the lights in it."""
    onto = _square(eye, _AROUND * apart, leans, _EYE)
    shown = cv2.warpAffine(picture, onto, (_EYE, _EYE), flags=cv2.INTER_AREA)
    grey = cv2.GaussianBlur(cv2.cvtColor(shown, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.5)
    slope_x, slope_y = cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1)
    steep = np.hypot(slope_x, slope_y)
    edge = steep > steep.mean() + 0.4 * steep.std()
    if not edge.any():
        return eye, (0.0, 0.0), (0.0, 0.0)
    y, x = np.nonzero(edge)
    steep, slope_x, slope_y = steep[edge], slope_x[edge], slope_y[edge]
    beside = float(np.percentile(grey, 75))
    across, down, likely = _places()
    to_x, to_y = x - across[..., None], y - down[..., None]
    far = np.hypot(to_x, to_y) + 1e-3
    # From the middle of a pupil, every edge around it gets lighter straight outwards.
    outwards = np.maximum(0, (to_x * slope_x + to_y * slope_y) / (far * steep)) ** 2
    counts = np.minimum(steep, np.percentile(steep, 80)) * ((far > 3) & (far < 15))
    # Darker than what is around this eye: beside white, every spot on dark skin is about as dark.
    dark = np.maximum(0.0, beside - grey[12 : _EYE - 12, 6 : _EYE - 6])
    score = (outwards * counts).sum(-1) * dark * likely
    row, column = np.unravel_index(int(score.argmax()), score.shape)
    at_x, at_y = int(across[row, column]), int(down[row, column])

    def look(eye_in_grey: np.ndarray) -> tuple[float, float]:
        own = float(eye_in_grey[at_y - 2 : at_y + 3, at_x - 2 : at_x + 3].mean())
        flat = eye_in_grey < (beside + own) / 2
        return (beside - own) / max(1.0, beside), _high(flat, at_x, at_y)

    place = _back(np.array([[at_x, at_y]], float), onto)[0]
    return place, look(_without_reflections(shown)), look(grey)


def _without_reflections(eye: np.ndarray) -> np.ndarray:
    """The eye in grey, its pupil as dark as it is beside the light that shines in it."""
    spot = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_REFLECTION, _REFLECTION))
    grey = cv2.morphologyEx(cv2.cvtColor(eye, cv2.COLOR_BGR2GRAY), cv2.MORPH_OPEN, spot)
    return cv2.GaussianBlur(grey.astype(np.float32), (0, 0), 1.5)


def _high(dark: np.ndarray, across: int, down: int) -> float:
    """How high the dark spot around this place is, in times its width."""
    column = dark[:, across - 2 : across + 3].mean(axis=1) > 0.5
    row = dark[down - 2 : down + 3].mean(axis=0) > 0.5
    return _reach(column, down) / _reach(row, across)


def _reach(line: np.ndarray, start: int) -> int:
    """How long the piece of this line around `start` is."""
    ends = np.flatnonzero(~line)
    before, after = ends[ends < start], ends[ends > start]
    return int((after[0] if len(after) else len(line)) - (before[-1] if len(before) else -1) - 1)


def _light_of(
    picture: np.ndarray, middle: np.ndarray, apart: float, leans: float
) -> tuple[float, float, tuple[float, float]]:
    """How light the face is, how much of it is burnt out, and its tint."""
    onto = _square(middle, 4 * apart, leans, 128)
    shown = cv2.warpAffine(
        picture, onto, (128, 128), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE
    )
    (left, top), (right, bottom) = (np.array(_FACE) * 32 + 64).round().astype(int)
    face = shown[top:bottom, left:right].astype(np.float32) / 255
    grey = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY)
    _, a, b = cv2.split(cv2.cvtColor(face, cv2.COLOR_BGR2LAB))
    burnt = float((grey > 250 / 255).mean())
    return float(grey.mean()), burnt, (float(a.mean()), float(b.mean()))
