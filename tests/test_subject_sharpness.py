"""Whether a picture the frame measure calls soft is blurred where it matters.

The stored sharpness is one number for the whole frame. A portrait against a blurred background
reads as soft on it, and so do a cat, a child asleep in dim light and a coast under a plain sky.
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageFilter

from immich_memories.analysis.preparation.pixels import pixel_facts
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_BLURRED,
    FACE_SHARP,
    IN_MOTION,
    NO_FACE,
    NOT_MEASURED,
    face_sharpness,
    sharp_enough_to_add,
    subject_reading,
)

SIZE = (1440, 1080)
FACE = (0.35, 0.3, 0.6, 0.7)
CORNER = (0.0, 0.0, 0.2, 0.2)
# The library's line: below it a whole frame is called soft.
LINE = 150.0


def _scene() -> Image.Image:
    """Broad light and shade, as on any face, with fine detail everywhere on top."""
    dice = np.random.default_rng(3)
    shade = Image.fromarray(dice.integers(30, 226, (6, 8), dtype=np.uint8))
    detail = Image.fromarray(dice.integers(60, 196, (108, 144), dtype=np.uint8))
    layers = [layer.resize(SIZE, Image.Resampling.BICUBIC) for layer in (shade, detail)]
    return Image.blend(*layers, 0.45).convert("RGB")


def _picture(*sharp, elsewhere_sharp=False) -> bytes:
    """The scene blurred, except inside the ``sharp`` boxes (or the other way round)."""
    scene = _scene()
    blurred = scene.filter(ImageFilter.GaussianBlur(14))
    inside, outside = (blurred, scene) if elsewhere_sharp else (scene, blurred)
    for left, top, right, bottom in sharp:
        box = tuple(
            round(share * side)
            for share, side in zip((left, top, right, bottom), SIZE * 2, strict=True)
        )
        outside.paste(inside.crop(box), box[:2])
    out = io.BytesIO()
    outside.save(out, "JPEG", quality=92)
    return out.getvalue()


def _frame_soft(preview: bytes) -> bool:
    return pixel_facts(preview)["sharpness"] < LINE


def _soft(preview: bytes, *faces) -> bool:
    return _read({"a": preview}, faces=faces)("a") == FACE_BLURRED


def _dim(preview: bytes) -> bytes:
    """The same picture in a dark room."""
    out = io.BytesIO()
    with Image.open(io.BytesIO(preview)) as lit:
        lit.point(lambda level: int(level * 0.3)).save(out, "JPEG", quality=92)
    return out.getvalue()


SHARP_FACE = _picture(FACE)
BLURRED_FACE = _picture(FACE, elsewhere_sharp=True)
ALL_BLURRED = _picture()


def test_a_sharp_face_on_a_blurred_background_is_not_blurry():
    assert _frame_soft(SHARP_FACE)  # what the stored fact says of it
    assert not _soft(SHARP_FACE, FACE)


def test_a_sharp_face_in_a_dark_room_is_not_blurry():
    dim = _dim(SHARP_FACE)
    assert _frame_soft(dim)
    assert not _soft(dim, FACE)


def test_a_blurred_face_is_blurry_however_sharp_the_background():
    assert not _frame_soft(BLURRED_FACE)
    assert _soft(BLURRED_FACE, FACE)
    assert _soft(ALL_BLURRED, FACE)


def test_the_largest_face_is_the_subject():
    assert _soft(BLURRED_FACE, CORNER, FACE)
    assert not _soft(SHARP_FACE, CORNER, FACE)


def test_with_no_face_to_measure_a_picture_is_not_called_blurry():
    for faces in ((), ((0.01, 0.01, 0.03, 0.03),)):
        assert _read({"a": ALL_BLURRED}, faces=faces)("a") == NO_FACE


def test_a_face_is_as_sharp_near_as_far_and_less_so_when_blurred():
    """The same face, in a preview half as large, measures about the same."""
    with Image.open(io.BytesIO(SHARP_FACE)) as near:
        out = io.BytesIO()
        near.resize((SIZE[0] // 2, SIZE[1] // 2)).save(out, "JPEG", quality=92)
    near_by, far = (face_sharpness(p, [FACE])[0] for p in (SHARP_FACE, out.getvalue()))

    assert near_by == pytest.approx(far, abs=0.15)
    assert face_sharpness(ALL_BLURRED, [FACE])[0] < near_by / 2


def test_a_face_of_a_few_pixels_says_nothing():
    assert face_sharpness(SHARP_FACE, [(0.5, 0.5, 0.502, 0.502)]) == [None]


def _read(previews, *, moving=(), faces=(FACE,)):
    """The question as a run asks it: cached previews, Immich's faces."""
    ask = subject_reading(previews.get, lambda _asset: faces, moving)
    return lambda name: ask(SimpleNamespace(id=name))


def test_a_run_asks_the_face_and_says_when_it_cannot():
    previews = {"sharp": SHARP_FACE, "blurred": BLURRED_FACE, "broken": b"not a picture"}
    read = _read(previews, moving={"blurred"})

    assert {name: read(name) for name in (*previews, "gone")} == {
        "sharp": FACE_SHARP,
        "blurred": FACE_BLURRED,  # a face answers for itself, whatever the clip does
        "broken": NOT_MEASURED,
        "gone": NOT_MEASURED,
    }


def test_with_no_face_only_a_live_photo_s_movement_explains_the_blur():
    read = _read({"cat": ALL_BLURRED, "crawling": ALL_BLURRED}, moving={"crawling"}, faces=())
    assert (read("cat"), read("crawling")) == (NO_FACE, IN_MOTION)


@pytest.mark.parametrize(
    ("reading", "marked", "added"),
    [
        (FACE_SHARP, True, True),
        (FACE_BLURRED, False, False),
        (IN_MOTION, True, True),
        # A cat, a hug from behind: nothing tells the sharp one from the blurred one.
        (NO_FACE, True, False),
        (NO_FACE, False, True),
        (NOT_MEASURED, True, False),
        (NOT_MEASURED, False, True),
    ],
)
def test_what_may_be_added_where_nothing_asked_for_it(reading, marked, added):
    assert sharp_enough_to_add(reading, marked=marked) is added
