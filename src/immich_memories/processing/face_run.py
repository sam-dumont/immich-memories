"""One person's face through time: a photo every tenth of a second, the eyes always on the same two
points of the screen. The last few stay longer, and the last face opens onto its whole photo.

A photo is turned, scaled and moved as a whole, never bent. With complex numbers that is one
product and one sum, `scale * point + shift`, and the two eyes say what they are.
"""

from __future__ import annotations

import cmath
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from immich_memories.processing.film_light import as_film, as_video
from immich_memories.processing.group_curves import FRAME
from immich_memories.processing.picture_mix import OrdinaryRgb

__all__ = [
    "FACES",
    "FACE_RUN",
    "OPENS",
    "Eyes",
    "Face",
    "FaceRun",
    "Window",
    "apart_on",
    "bare_share",
    "run_of",
]

# The effect's name, and the option of its unit with where the eyes are on every photo.
FACE_RUN = "face_run"
FACES = "faces"

Eyes = tuple[tuple[float, float], tuple[float, float]]
# The part of a photo that fills the screen: left, top, width and height, in shares of it.
Window = tuple[float, float, float, float]

# In frames of a film at 30 a second, as the run was tuned: a face, and the last ones.
_A_FACE = 3
_LAST_FACES = (9, 12, 18, 30)
# Time to spare goes to so many faces before those, a frame each, the last of them first.
_SLOWS_OVER = 14
# On an upright screen of 1080 by 1920: how far apart the eyes are, and the middle between them.
_APART, _ACROSS, _DOWN = 360 / 1080, 0.5, 800 / 1920
# The last face stands a little longer, then the screen opens to its whole photo.
_RESTS, _MOVES = 10 * FRAME, 34 * FRAME
OPENS = _RESTS + _MOVES
# From there on the photo comes this much nearer, in so many seconds.
_NEARER, _NEARER_IN = 0.03, 196 * FRAME
# The light a face goes towards, in shares of white, how far, and the most it is changed for that.
_LIGHT, _TOWARDS_IT, _DARKER, _LIGHTER = 158 / 255, 0.55, 0.82, 1.28
_TOWARDS_THE_TINT = 0.4
# The linear light of BT.709 colours as BT.2020 has it (BT.2087), which every HDR film is in, and the
# gamma of ordinary video.
_WIDE = np.array(
    [[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.088, 0.8956]], np.float32
)
_NARROW = np.linalg.inv(_WIDE).astype(np.float32)
_LUMA = np.array([0.2627, 0.678, 0.0593], np.float32)
_SCREEN = 2.4
# How much HLG bends light on its way to the screen (BT.2100), and what counts as none.
_HLG, _DARK = 1.2, 1e-9
# This far on the way out, the photo has its own light and tint again.
_ITS_OWN = 0.4


@dataclass(frozen=True, slots=True)
class Face:
    """Where the eyes are on a photo, in shares of it, the one on its left first; how light the
    face is, from 0 to 1, and its tint, the a and b of LAB."""

    eyes: Eyes
    light: float
    tint: tuple[float, float]

    def as_record(self) -> list[float]:
        """The same as JSON values: the eyes, the light and the tint."""
        (left, down), (right, further_down) = self.eyes
        numbers = (left, down, right, further_down, self.light, *self.tint)
        return [round(number, 5) for number in numbers]

    @classmethod
    def from_record(cls, record: Sequence[float]) -> Face:
        left, down, right, further_down, light, a, b = map(float, record)
        return cls(((left, down), (right, further_down)), light, (a, b))


def run_of(count: int, frames: int) -> list[tuple[int, int]]:
    """Which of so many faces a run of so many frames shows, 30 a second, and how long each stays.

    All of them where there is time. With less, fewer from all along, the first and the last among
    them: none is ever shown shorter.
    """
    # The two that stay longest can lend this much each.
    lent = 6
    slow = list(_LAST_FACES)
    most = (frames - sum(slow) + 2 * lent) // _A_FACE + len(slow)
    shown = max(len(slow) + 1, min(count, most))
    if shown < count:
        which = [round(n * (count - 1) / (shown - 1)) for n in range(shown)]
    else:
        which = list(range(count))
    quick = [_A_FACE] * (len(which) - len(slow))
    spare = frames - sum(slow) - sum(quick)
    for n in range(-spare):
        slow[-1 - n % 2] -= 1
    for n in range(spare):
        quick[-1 - n % min(_SLOWS_OVER, len(quick))] += 1
    return list(zip(which, quick + slow, strict=True))


def apart_on(canvas: tuple[int, int]) -> float:
    """How many pixels are between the eyes on a screen of this size."""
    return _APART * min(canvas)


def bare_share(eyes: Eyes, photo: tuple[int, int], canvas: tuple[int, int]) -> float:
    """How much of a screen of this size a photo of this width and height leaves empty with the
    eyes at their places, from 0 to 1."""
    scale, shift = _on_the_eyes(eyes, photo, canvas)
    across, down = np.meshgrid(
        (np.arange(32) + 0.5) / 32 * canvas[0], (np.arange(32) + 0.5) / 32 * canvas[1]
    )
    seen = (across + 1j * down - shift) / scale
    inside = (seen.real >= 0) & (seen.real < photo[0]) & (seen.imag >= 0) & (seen.imag < photo[1])
    return 1 - float(inside.mean())


def _between(canvas: tuple[int, int]) -> complex:
    """The middle between the eyes on a screen of this size."""
    return complex(canvas[0] * _ACROSS, canvas[1] * _DOWN)


def _on_the_eyes(
    eyes: Eyes, photo: tuple[int, int], canvas: tuple[int, int]
) -> tuple[complex, complex]:
    left, right = (complex(x * photo[0], y * photo[1]) for x, y in eyes)
    apart = apart_on(canvas)
    scale = apart / (right - left)
    return scale, _between(canvas) - apart / 2 - scale * left


class FaceRun:
    """Draws the faces of one run on a screen of this size, a photo at a time.

    `transfer` is the kind of HDR film its pictures are in, "pq" or "hlg". There they are blurred and
    mixed in ordinary video's values (`picture_mix`).
    """

    def __init__(
        self, faces: Sequence[Face], canvas: tuple[int, int], transfer: str | None = None
    ) -> None:
        self._faces, self._canvas = faces, canvas
        self._transfer = transfer if transfer in ("pq", "hlg") else None
        self._space = None if self._transfer is None else OrdinaryRgb(self._transfer)
        self._tint = np.median([face.tint for face in faces], axis=0)

    def face(self, number: int, photo: np.ndarray) -> np.ndarray:
        """The screen with this face."""
        face = self._faces[number]
        scale, shift = self._near(face, photo)
        # The rest of a large photo would cost memory for nothing.
        part, corner = _on_the_screen(photo, scale, shift, self._canvas)
        evened = self._to_mix(self._evened(part, face))
        return self._to_film(_laid(evened, scale, shift + scale * corner, self._canvas))

    def _to_mix(self, picture: np.ndarray) -> np.ndarray:
        return picture if self._space is None else self._space.there(picture)

    def _to_film(self, picture: np.ndarray) -> np.ndarray:
        return picture if self._space is None else self._space.back(picture)

    def _near(self, face: Face, photo: np.ndarray) -> tuple[complex, complex]:
        rows, columns = photo.shape[:2]
        return _on_the_eyes(face.eyes, (columns, rows), self._canvas)

    def opening(self, photo: np.ndarray, window: Window) -> Callable[[float], np.ndarray]:
        """From the last face to this part of its photo: the screen after so many seconds."""
        face = self._faces[-1]
        near, near_shift = self._near(face, photo)
        middle = _between(self._canvas)
        far, far_shift = self._filling(window, photo)
        eyes = (middle - near_shift) / near
        lands = far * eyes + far_shift
        evened = self._to_mix(self._evened(photo, face))
        photo = self._to_mix(photo)
        whole = _laid(photo, far, far_shift, self._canvas)

        def at(t: float) -> np.ndarray:
            return self._to_film(drawn(t))

        def drawn(t: float) -> np.ndarray:
            way = _eased(min(1.0, max(0.0, (t - _RESTS) / _MOVES)))
            if way >= 1:
                return _nearer(whole, 1 + _NEARER * min(1.0, (t - OPENS) / _NEARER_IN))
            scale = cmath.exp((1 - way) * cmath.log(near) + way * cmath.log(far))
            # The eyes have gone as far as the view has opened: it opens around them.
            gone = (1 / abs(scale) - 1 / abs(near)) / (1 / abs(far) - 1 / abs(near))
            shift = middle + (lands - middle) * gone - scale * eyes
            shown = _laid(photo, scale, shift, self._canvas)
            if way > _ITS_OWN:
                return shown
            own = way / _ITS_OWN
            before = _laid(evened, scale, shift, self._canvas)
            return cv2.addWeighted(before, 1 - own, shown, own, 0)

        return at

    def _filling(self, window: Window, photo: np.ndarray) -> tuple[complex, complex]:
        rows, columns = photo.shape[:2]
        left, top, width, height = window
        scale = max(self._canvas[0] / (width * columns), self._canvas[1] / (height * rows))
        middle = complex((left + width / 2) * columns, (top + height / 2) * rows)
        return complex(scale), complex(self._canvas[0] / 2, self._canvas[1] / 2) - scale * middle

    def _evened(self, photo: np.ndarray, face: Face) -> np.ndarray:
        """The photo part of the way to one light and one tint for all the faces, so that the run
        doesn't flash."""
        most = float(np.iinfo(photo.dtype).max)
        shares = photo.astype(np.float32) / most
        if self._transfer is None:
            evened = self._towards_the_others(shares, face)
        else:
            # An HDR film's values follow light in another way: evened as they are, a dark photo gets
            # too light. What is lighter than white, or stronger than ordinary video has it, comes
            # back with what is added here.
            video = _as_ordinary(shares, self._transfer)
            changed = self._towards_the_others(video, face)
            evened = shares + _as_hdr(changed, self._transfer) - _as_hdr(video, self._transfer)
        return np.clip(np.rint(evened * most), 0, most).astype(photo.dtype)

    def _towards_the_others(self, video: np.ndarray, face: Face) -> np.ndarray:
        lab = cv2.cvtColor(video, cv2.COLOR_RGB2LAB)
        light = np.clip(lab[..., 0] / 100, 0, 1)
        power = float(np.clip((_LIGHT / face.light) ** _TOWARDS_IT, _DARKER, _LIGHTER))
        lab[..., 0] = 100 * (1 - (1 - light) ** power if power > 1 else light ** (1 / power))
        # The deepest shadows and the brightest lights keep most of the tint they have.
        share = np.minimum(1, np.minimum(light * 3, (1 - light) * 4 + 0.25))
        for n in (0, 1):
            lab[..., n + 1] += _TOWARDS_THE_TINT * (self._tint[n] - face.tint[n]) * share
        return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def _as_ordinary(shares: np.ndarray, transfer: str) -> np.ndarray:
    """An HDR film's colours as ordinary video has them."""
    light = as_video(shares, transfer) ** _SCREEN
    if transfer == "hlg":
        # HLG bends a colour by how light it is as a whole, not each of its parts on its own.
        light = light ** (1 / _HLG)
        light *= np.maximum(light @ _LUMA, _DARK)[..., None] ** (_HLG - 1)
    return (np.clip(light @ _NARROW.T, 0, 1) ** (1 / _SCREEN)).astype(np.float32)


def _as_hdr(video: np.ndarray, transfer: str) -> np.ndarray:
    light = np.clip(video, 0, 1) ** _SCREEN @ _WIDE.T
    if transfer == "hlg":
        light *= np.maximum(light @ _LUMA, _DARK)[..., None] ** (1 / _HLG - 1)
        light = light**_HLG
    return as_film(light ** (1 / _SCREEN), transfer)


def _eased(x: float) -> float:
    return 4 * x**3 if x < 0.5 else 1 - (2 - 2 * x) ** 3 / 2


def _on_the_screen(
    photo: np.ndarray, scale: complex, shift: complex, canvas: tuple[int, int]
) -> tuple[np.ndarray, complex]:
    """The part of the photo that is on the screen, or mirrored on it, and where it starts."""
    rows, columns = photo.shape[:2]
    corners = [(complex(x, y) - shift) / scale for x in (0, canvas[0]) for y in (0, canvas[1])]
    across, down = [at.real for at in corners], [at.imag for at in corners]
    outside = max(0.0, -min(across), -min(down), max(across) - columns, max(down) - rows)
    # What is mirrored lies as far inside as it shows outside. The photo is halved up to three times.
    spare = outside + 8
    left, top = (max(0, int(min(line) - spare) // 8 * 8) for line in (across, down))
    right, bottom = (int(max(line) + spare) // 8 * 8 + 8 for line in (across, down))
    return photo[top:bottom, left:right], complex(left, top)


def _laid(photo: np.ndarray, scale: complex, shift: complex, canvas: tuple[int, int]) -> np.ndarray:
    """The photo on the screen. Where it ends inside of it, its own edge goes on, mirrored and
    blurred."""
    while abs(scale) < 0.5:
        photo = cv2.resize(photo, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        shift += scale * (0.5 + 0.5j)
        scale *= 2
    onto = np.array([[scale.real, -scale.imag, shift.real], [scale.imag, scale.real, shift.imag]])
    how = cv2.INTER_LINEAR if abs(scale) < 1 else cv2.INTER_CUBIC
    shown = cv2.warpAffine(photo, onto, canvas, flags=how)
    there = cv2.warpAffine(np.full(photo.shape[:2], 255, np.uint8), onto, canvas)
    if there.min() == 255:
        return shown
    unit = min(canvas) / 1080
    side = 2 * round(4 * unit) + 1
    there = cv2.erode(there, np.ones((side, side), np.uint8), borderValue=255)
    share = cv2.GaussianBlur(there, (0, 0), 5 * unit)[..., None] / 255.0
    beyond = cv2.warpAffine(photo, onto, canvas, borderMode=cv2.BORDER_REFLECT_101)
    beyond = cv2.GaussianBlur(beyond, (0, 0), 22 * unit)
    return np.rint(shown * share + beyond * (1 - share)).astype(photo.dtype)


def _nearer(frame: np.ndarray, by: float) -> np.ndarray:
    if by <= 1:
        return frame
    rows, columns = frame.shape[:2]
    onto = np.array([[by, 0, (1 - by) * columns / 2], [0, by, (1 - by) * rows / 2]])
    return cv2.warpAffine(frame, onto, (columns, rows), borderMode=cv2.BORDER_REPLICATE)
