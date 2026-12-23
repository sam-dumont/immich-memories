"""A photo is blurry when its subject is, not when its background is.

The stored sharpness is one number for the whole frame. A portrait against a blurred
background reads as soft on it, and a month lost its only shared screen to that.
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageFilter

from immich_memories.analysis.preparation import pixels
from immich_memories.analysis.preparation.pixels import pixel_facts
from immich_memories.analysis.preparation.subject_sharpness import (
    subject_is_soft,
    subject_softness,
)
from tests.annotation_rows import add_rows, annotation_store

SIZE = (1440, 1080)
FACE = (0.35, 0.3, 0.6, 0.7)
CORNER = (0.0, 0.0, 0.2, 0.2)
# The library's line: below it a whole frame is called soft.
LINE = 260.0


def _scene() -> Image.Image:
    """Detail everywhere, at the scale a face or foliage has on a preview."""
    noise = np.random.default_rng(3).integers(70, 190, (108, 144), dtype=np.uint8)
    return Image.fromarray(noise).resize(SIZE, Image.Resampling.BICUBIC).convert("RGB")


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
    return subject_is_soft(preview, faces, LINE, frame_soft=_frame_soft(preview))


SHARP_FACE = _picture(FACE)
BLURRED_FACE = _picture(FACE, elsewhere_sharp=True)
ALL_BLURRED = _picture()


def test_a_sharp_subject_on_a_blurred_background_is_not_blurry():
    assert _frame_soft(SHARP_FACE)  # what the stored fact says of it
    assert not _soft(SHARP_FACE, FACE)
    assert not _soft(SHARP_FACE)  # nobody's face was read: its middle is sharp


def test_a_blurred_subject_is_blurry_however_sharp_the_background():
    assert not _frame_soft(BLURRED_FACE)
    assert _soft(BLURRED_FACE, FACE)


def test_a_picture_blurred_everywhere_is_blurry():
    assert _soft(ALL_BLURRED, FACE)
    assert _soft(ALL_BLURRED)


def test_the_largest_face_is_the_subject():
    assert _soft(BLURRED_FACE, CORNER, FACE)
    assert not _soft(SHARP_FACE, CORNER, FACE)


def test_with_no_face_a_sharp_corner_saves_nothing_and_a_sharp_frame_stays_sharp():
    assert _soft(_picture(CORNER))
    assert not _soft(_picture((0, 0, 1, 1)))


def test_a_face_too_small_to_measure_leaves_it_to_the_picture():
    speck = (0.01, 0.01, 0.03, 0.03)
    assert not _soft(SHARP_FACE, speck)
    assert _soft(ALL_BLURRED, speck)


def _softness(previews, *, measured=True):
    """The question as a run asks it: the library's banked line, cached previews, Immich's faces."""
    store = annotation_store()
    if measured:
        row = {"asset_id": "a", "producer_key": pixels.PRODUCER_KEY, "sharpness": LINE}
        add_rows(store, "pixel_facts", row | {"needs_rotation": False})
        pixels.refresh_threshold(store)
    return subject_softness(store, previews.get, lambda _asset: (FACE,))


def test_a_run_reads_the_librarys_own_line_and_falls_back_to_the_frame():
    sharp, blurred, broken, gone = (SimpleNamespace(id=name) for name in "sbxg")
    previews = {"s": SHARP_FACE, "b": BLURRED_FACE, "x": b"not a picture"}
    # Nothing measured yet: the frame's own answer stands.
    assert _softness(previews, measured=False)(sharp, True)

    soft = _softness(previews)

    assert not soft(sharp, True)
    assert soft(blurred, False)
    for unread in (broken, gone):
        assert soft(unread, True)
        assert not soft(unread, False)
