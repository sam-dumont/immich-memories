"""In a standard film a gain-mapped photo is the standard picture saved in its file (#3445)."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from immich_memories.photos import photo_pipeline
from immich_memories.processing import hdr_utilities
from immich_memories.processing.encoding_plan import HdrTransfer

RED = (200, 40, 40)
BLUE = (40, 40, 200)


def _ultra_hdr(path: Path, *, orientation: int = 1, icc: bytes | None = None) -> Path:
    """An Ultra HDR JPEG, red on the left and blue on the right, with a full gain map."""
    picture = Image.new("RGB", (160, 96), RED)
    picture.paste(BLUE, (80, 0, 160, 96))
    exif = Image.Exif()
    exif[274] = orientation
    base, gain = io.BytesIO(), io.BytesIO()
    picture.save(
        base, "JPEG", quality=95, subsampling=0, exif=exif, icc_profile=icc,
        comment=b"hdrgm:Version=1.0",
    )  # fmt: skip
    Image.new("L", picture.size, 255).save(gain, "JPEG", quality=95)
    path.write_bytes(base.getvalue() + gain.getvalue())
    return path


def _still(path: Path, folder: Path, transfer: HdrTransfer):
    still = photo_pipeline.film_still(path, (400, 400), folder, film_transfer=transfer)
    assert still is not None
    return still


def test_the_picture_in_the_file_is_shown_as_it_is(tmp_path):
    still = _still(_ultra_hdr(tmp_path / "p.jpg"), tmp_path, HdrTransfer.NONE)

    assert still.pixels.dtype == np.uint8
    assert np.abs(still.pixels[48, 30].astype(int) - RED).max() <= 3
    assert np.abs(still.pixels[48, 130].astype(int) - BLUE).max() <= 3


def test_it_is_turned_upright(tmp_path):
    # Orientation 6: the camera was turned, so the stored left side is the top.
    still = _still(_ultra_hdr(tmp_path / "p.jpg", orientation=6), tmp_path, HdrTransfer.NONE)

    assert still.pixels.shape[:2] == (160, 96)
    assert np.abs(still.pixels[30, 48].astype(int) - RED).max() <= 3
    assert np.abs(still.pixels[130, 48].astype(int) - BLUE).max() <= 3


def test_a_wide_colour_profile_is_brought_to_the_films_colours(tmp_path, monkeypatch):
    # WHY: Pillow can't build a Display P3 profile, and a phone's own isn't ours to ship. An
    # sRGB one that passes for P3, and a conversion that inverts, show the route is taken.
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    monkeypatch.setattr("immich_memories.photos.animator._is_display_p3", lambda _icc: True)
    converted = []

    def to_srgb(image, profile):
        converted.append(profile)
        return Image.eval(image, lambda value: 255 - value)

    monkeypatch.setattr("immich_memories.photos.animator._convert_p3_to_srgb", to_srgb)
    still = _still(_ultra_hdr(tmp_path / "p.jpg", icc=icc), tmp_path, HdrTransfer.NONE)

    assert converted == [icc]
    assert np.abs(still.pixels[48, 30].astype(int) - (255 - np.array(RED))).max() <= 3


def test_without_zscale_the_photo_keeps_its_levels(tmp_path, monkeypatch):
    # WHY: whether this machine's ffmpeg has zscale must not decide the test.
    monkeypatch.setattr(hdr_utilities, "check_zscale_available", lambda: False)

    still = _still(_ultra_hdr(tmp_path / "p.jpg"), tmp_path, HdrTransfer.PQ)

    assert np.abs(still.pixels[48, 30].astype(int) - RED).max() <= 3


@pytest.mark.parametrize("transfer", [HdrTransfer.PQ, HdrTransfer.HLG])
def test_an_hdr_film_still_gets_the_gain_map(tmp_path, transfer, monkeypatch):
    if not hdr_utilities.check_zscale_available():
        pytest.skip("an HDR film needs zscale")
    asked = []
    prepare = photo_pipeline.prepare_photo_source

    def spy(*args, **kwargs):
        asked.append(prepare(*args, **kwargs))
        return asked[-1]

    monkeypatch.setattr(photo_pipeline, "prepare_photo_source", spy)
    _still(_ultra_hdr(tmp_path / "p.jpg"), tmp_path, transfer)

    assert [prepared.has_gain_map for prepared in asked] == [True]
