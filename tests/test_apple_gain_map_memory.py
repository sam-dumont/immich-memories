"""An Apple gain-mapped HEIC becomes the same HDR pixels without full-size float copies (#1527)."""

from __future__ import annotations

import tracemalloc

import numpy as np
import pytest
from PIL import Image

from immich_memories.photos import animator
from tests.iphone_photo import iphone_photo

pi_heif = pytest.importorskip("pi_heif")


@pytest.fixture
def gain_mapped(tmp_path):
    def make(width: int, height: int):
        x = np.linspace(0, 255, width, dtype=np.float32)[None, :]
        y = np.linspace(0, 255, height, dtype=np.float32)[:, None]
        pixels = np.stack([x + 0 * y, y + 0 * x, (x + y) / 2], axis=-1).astype(np.uint8)
        across, down = np.arange(width // 4)[None, :], np.arange(height // 4)[:, None]
        gain = Image.fromarray(((across + down) * 7 % 256).astype(np.uint8), "L")
        path = iphone_photo(tmp_path / "IMG_0001.HEIC", Image.fromarray(pixels), gain)
        [picture] = pi_heif.open_heif(path)
        [[item]] = picture.info["aux"].values()
        return path, picture.get_aux_image(item).to_pillow()

    return make


def _expected(path, gain_map: Image.Image, headroom: float) -> np.ndarray:
    with Image.open(path) as opened:
        sdr = np.asarray(opened.convert("RGB"), dtype=np.float64) / 255.0
    gain = np.asarray(gain_map.resize(sdr.shape[1::-1], Image.Resampling.LANCZOS), dtype=np.float64)
    gain = gain / 255.0

    def eotf(v):
        return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)

    linear = eotf(sdr) * (1.0 + (headroom - 1.0) * eotf(gain))[:, :, None]
    return np.clip(linear / headroom, 0, 1) * 65535


def test_the_gain_map_is_applied_in_linear_light_to_every_pixel(tmp_path, gain_mapped):
    path, gain = gain_mapped(96, 64)
    prepared = animator.prepare_photo_source(path, tmp_path)

    assert prepared.has_gain_map
    assert prepared.peak_nits == int(animator._headroom_from_stops(1.01, 0.00608) * 203)
    written = prepared.pixels
    assert written is not None
    assert written.dtype == np.uint16
    expected = _expected(path, gain, prepared.peak_nits / 203)
    assert np.abs(written.astype(np.float64) - expected).max() <= 70


def test_known_pixels_keep_their_light():
    """Values from before Android's photos were given another formula, to the code or so that a
    machine's rounding takes."""
    pixels = np.array([[[255, 225, 128], [40, 200, 10]]], np.uint8)
    lit = animator._gain_mapped_bgr16(pixels, np.array([[90, 255]], np.uint8), 5.956)

    known = np.array([[[3578, 12482, 16578], [198, 37851, 1390]]])
    assert np.abs(lit.astype(int) - known).max() <= 1


def test_applying_a_gain_map_holds_no_full_size_float_copies(tmp_path, gain_mapped):
    # The strips it works in are the same for any photo, so a small one would mostly weigh those.
    width, height = 2400, 1800
    path, _gain = gain_mapped(width, height)
    tracemalloc.start()
    try:
        animator.prepare_photo_source(path, tmp_path)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The 16-bit result is 6 bytes a pixel. A float32 RGB copy is 12 on its own;
    # the whole-image maths used to hold several at once (about 75 bytes a pixel).
    assert peak < width * height * 16
