"""Whether a picture the frame measure calls soft is blurred where it matters.

`pixel_facts` measures the whole frame, and a line calls a picture SOFT when that measure is in
the library's lowest tenth. A portrait in front of a blurred background lands there, and so does
a coast under a clear sky. This asks the largest face instead.

It is asked about few pictures: those that may join a shared screen, and those of a moment a
short film left out for the mark alone. The preview is the one the run already holds.
`face_views` keeps the same measure for the choice between two shots of a moment.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Collection, Sequence
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from immich_memories.analysis.preparation.pixels import laplacian

Box = tuple[float, float, float, float]

FACE_SHARP = "face sharp"
FACE_BLURRED = "face blurred"
NO_FACE = "no face"
# A Live Photo whose clip moves: its still is one frame of something happening.
IN_MOTION = "live photo in motion"
NOT_MEASURED = "not measured"

# The longest side a face is measured at: large and small faces then compare.
_MEASURED_AT = 64
# A smaller one shows nothing of itself, sharp or not.
_FEWEST_PIXELS = 6
# How much a sharp face's edges vary for its own contrast, so dim light changes nothing. On 1,750
# faces of five libraries the usual one is at 0.46 to 0.68, whatever its size. Blurred by 3 % of
# its height it falls to 0.1, the smallest ones to 0.3.
_SHARP_EDGES = 0.45
_FAINTEST = 4.0
# Under this share of a sharp face's edges, a face is blurred.
_BLURRED = 0.45
# A face under this share of the picture's longer side is no subject to ask.
_SUBJECT = 0.04
# Names the measurement a kept answer came from.
FACE_DETAIL_METHOD = "face-sharpness-v1"


def face_sharpness(preview: bytes, faces: Sequence[Box]) -> list[float | None]:
    """How sharp each face is, 0 to 1; None for one too small to tell.

    ``faces`` are (left, top, right, bottom) shares of the frame.
    """
    with Image.open(io.BytesIO(preview)) as original:
        picture = ImageOps.exif_transpose(original).convert("L")
    return [_sharpness(picture, face) for face in faces]


def _sharpness(picture: Image.Image, face: Box) -> float | None:
    width, height = picture.size
    left, top = max(0, int(face[0] * width)), max(0, int(face[1] * height))
    right, bottom = (
        min(width, math.ceil(face[2] * width)),
        min(height, math.ceil(face[3] * height)),
    )
    if min(right - left, bottom - top) < _FEWEST_PIXELS:
        return None
    cut = picture.crop((left, top, right, bottom))
    cut.thumbnail((_MEASURED_AT, _MEASURED_AT), Image.Resampling.BOX)
    luma = np.asarray(cut, dtype=np.float32)
    if min(luma.shape) < 3:
        return None
    edges = float(laplacian(luma).std()) / (float(luma.std()) + _FAINTEST)
    return round(min(1.0, edges / _SHARP_EDGES), 3)


def subject_reading(
    read_preview: Callable[[str], bytes | None],
    face_boxes: Callable[[Any], Sequence[Box]] | None,
    moving: Collection[str] = (),
) -> Callable[[Any], str]:
    """What an asset's subject says about its sharpness: a face's answer, or why there is none.

    ``moving`` are the Live Photos whose clip measured as motion.
    """

    def read(asset: Any) -> str:
        preview = read_preview(asset.id)
        if not preview:
            return NOT_MEASURED
        faceless = IN_MOTION if asset.id in moving else NO_FACE
        return _face_reading(preview, face_boxes(asset) if face_boxes else ()) or faceless

    return read


def _face_reading(preview: bytes, faces: Sequence[Box]) -> str | None:
    """The largest face's answer, None when there is no face to ask."""
    large = max(faces, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]), default=None)
    try:
        if large is None or not _is_a_subject(preview, large):
            return None
        sharp = face_sharpness(preview, [large])[0]
    except (OSError, ValueError):  # an unreadable preview says nothing
        return NOT_MEASURED
    if sharp is None:
        return None
    return FACE_BLURRED if sharp < _BLURRED else FACE_SHARP


def _is_a_subject(preview: bytes, face: Box) -> bool:
    with Image.open(io.BytesIO(preview)) as original:
        width, height = ImageOps.exif_transpose(original).size
    shorter = min((face[2] - face[0]) * width, (face[3] - face[1]) * height)
    return shorter >= _SUBJECT * max(width, height)


def sharp_enough_to_add(reading: str, *, marked: bool) -> bool:
    """Whether a picture nothing asked for may be added: a face answers for it, and without
    one the frame's own mark does, unless the blur is a Live Photo's movement."""
    if reading in (FACE_SHARP, FACE_BLURRED):
        return reading == FACE_SHARP
    return reading == IN_MOTION or not marked
