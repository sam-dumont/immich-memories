"""Tests for Ultra HDR JPEG gain map extraction and application."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.photos import photo_pipeline
from immich_memories.photos.animator import prepare_photo_source
from immich_memories.photos.ultrahdr import (
    GainMapMetadata,
    apply_gain_map,
    extract_gain_map,
    is_ultra_hdr_jpeg,
    parse_hdrgm_metadata,
)
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.preparation_fallbacks import watching_fallbacks
from tests.conftest import HDR_SAMPLES, lfs_fixture
from tests.ultra_hdr_photo import TONES, asked_light, ultra_hdr, with_an_index, with_one_gain


@pytest.fixture
def sample() -> Path:
    return lfs_fixture(HDR_SAMPLES / "ultrahdr_colorful_daisies.jpg")


class TestIsUltraHdrJpeg:
    """Tests for Ultra HDR detection."""

    def test_detects_ultra_hdr_sample(self, sample):
        """Ultra HDR JPEG with gain map is detected."""
        assert is_ultra_hdr_jpeg(sample) is True

    def test_rejects_regular_jpeg(self, tmp_path):
        """Regular JPEG without gain map is not detected."""
        from PIL import Image

        regular = tmp_path / "regular.jpg"
        Image.new("RGB", (100, 100), "red").save(regular)
        assert is_ultra_hdr_jpeg(regular) is False


class TestExtractGainMap:
    """Tests for MPF gain map extraction."""

    def test_extracts_primary_and_gain_map(self, sample):
        """Extracts both primary SDR image and gain map from MPF container."""
        primary, gain_map = extract_gain_map(sample)
        assert primary.size[0] > 0
        assert primary.size[1] > 0
        assert gain_map.size[0] > 0
        assert gain_map.size[1] > 0

    def test_gain_map_is_smaller_than_primary(self, sample):
        """Gain map is typically lower resolution than primary."""
        primary, gain_map = extract_gain_map(sample)
        primary_pixels = primary.size[0] * primary.size[1]
        gm_pixels = gain_map.size[0] * gain_map.size[1]
        assert gm_pixels <= primary_pixels

    def test_raises_for_regular_jpeg(self, tmp_path):
        """Regular JPEG without MPF secondary image raises ValueError."""
        from PIL import Image

        regular = tmp_path / "regular.jpg"
        Image.new("RGB", (100, 100), "red").save(regular)
        with pytest.raises(ValueError, match="No secondary image"):
            extract_gain_map(regular)


class TestParseMetadata:
    """Tests for hdrgm XMP metadata parsing."""

    def test_reads_the_fields_a_phone_writes_beside_the_gain_map(self, sample):
        """The photo's own XMP only names the version; the numbers are in the gain map's."""
        meta = parse_hdrgm_metadata(sample)
        assert meta.gain_map_max == [2.58496]
        assert meta.hdr_capacity_max == 2.58496
        assert meta.offset_sdr == meta.offset_hdr == [0.0]

    def test_reads_one_value_and_three(self, tmp_path):
        photo = ultra_hdr(tmp_path / "p.jpg", (1.0,), GainMapMax=(1.0, 2.0, 1.5), Gamma=(0.5,))
        meta = parse_hdrgm_metadata(photo)
        assert meta.gain_map_max == [1.0, 2.0, 1.5]
        assert meta.gamma == [0.5]

    def test_fields_that_are_absent_have_the_formats_defaults(self, tmp_path):
        meta = parse_hdrgm_metadata(ultra_hdr(tmp_path / "p.jpg", (1.0,), GainMapMax=(2.0,)))
        assert meta.gain_map_min == [0.0]
        assert meta.gamma == [1.0]
        assert meta.offset_sdr == meta.offset_hdr == [1 / 64]
        assert meta.base_rendition_is_hdr is False

    def test_dataclass_defaults(self):
        """GainMapMetadata has correct ISO 21496-1 default values."""
        meta = GainMapMetadata()
        assert meta.hdr_capacity_min == 0.0
        assert meta.hdr_capacity_max == 1.0
        assert meta.gain_map_max == [1.0]


class TestApplyGainMap:
    """Tests for gain map application to reconstruct HDR."""

    def test_hdr_exceeds_sdr_range(self):
        """Reconstructed HDR values exceed 1.0 (headroom applied)."""
        sdr = np.full((10, 10, 3), 0.8, dtype=np.float32)
        gain_map = np.full((10, 10), 1.0, dtype=np.float32)
        meta = GainMapMetadata(hdr_capacity_max=1.0)
        hdr = apply_gain_map(sdr, gain_map, meta)
        assert hdr.max() > 1.0

    def test_zero_gain_map_preserves_sdr(self):
        """Gain map of all zeros produces values close to SDR."""
        sdr = np.full((10, 10, 3), 0.5, dtype=np.float32)
        gain_map = np.zeros((10, 10), dtype=np.float32)
        meta = GainMapMetadata(gain_map_min=[0.0], gain_map_max=[1.0])
        hdr = apply_gain_map(sdr, gain_map, meta)
        # With offset_sdr=1/64 and gain_min=0, min boost is 2^0=1.0
        # Result should be close to sdr + offset - offset = sdr
        assert abs(hdr.mean() - sdr.mean()) < 0.1

    def test_upsamples_gain_map(self):
        """Gain map at lower resolution is upsampled to match SDR."""
        sdr = np.full((100, 100, 3), 0.5, dtype=np.float32)
        gain_map = np.full((25, 25), 0.5, dtype=np.float32)
        meta = GainMapMetadata()
        hdr = apply_gain_map(sdr, gain_map, meta)
        assert hdr.shape == (100, 100, 3)

    def test_real_sample_produces_valid_output(self, sample):
        """Real Ultra HDR sample produces sensible HDR output."""
        primary, gm = extract_gain_map(sample)
        sdr = np.array(primary.convert("RGB"), dtype=np.float32) / 255.0
        gm_arr = np.array(gm.convert("L"), dtype=np.float32) / 255.0
        meta = parse_hdrgm_metadata(sample)
        hdr = apply_gain_map(sdr, gm_arr, meta)
        assert hdr.shape[2] == 3
        assert hdr.min() >= 0.0
        assert hdr.max() > 0.5  # Not all-black


_PLAIN = {"GainMapMax": (2.0,), "HDRCapacityMax": (2.0,)}
_EVERY_FIELD = {
    "GainMapMin": (-0.5,),
    "GainMapMax": (2.0,),
    "Gamma": (0.7,),
    "OffsetSDR": (0.03,),
    "OffsetHDR": (0.01,),
    "HDRCapacityMax": (2.0,),
}
_A_GAIN_PER_COLOUR = {"GainMapMax": (1.0, 2.0, 1.5), "HDRCapacityMax": (2.0,)}


def _light(photo: Path, folder: Path) -> np.ndarray:
    """The light of each tone's band in the prepared photo, in RGB; white is 1."""
    prepared = prepare_photo_source(photo, folder)
    assert prepared.has_gain_map
    pixels = prepared.pixels
    bands = np.array_split(pixels, len(TONES), axis=1)
    middles = [np.median(band[:, 10:-10], axis=(0, 1)) for band in bands]
    return np.array(middles) / 65535 * prepared.peak_nits / 203


@pytest.mark.parametrize("fields", [_PLAIN, _EVERY_FIELD, _A_GAIN_PER_COLOUR])
def test_a_photo_is_as_light_as_the_format_says(tmp_path, fields):
    gains = (0.35, 0.35, 0.35)
    light = _light(ultra_hdr(tmp_path / "p.jpg", gains, **fields), tmp_path)

    assert light == pytest.approx(asked_light(gains, fields), rel=0.02)


def test_the_strongest_gain_keeps_light_tones_apart(tmp_path):
    gains = (1.0, 1.0, 1.0)
    white, light_grey, _ = _light(ultra_hdr(tmp_path / "p.jpg", gains, **_PLAIN), tmp_path)

    assert white == pytest.approx(4, rel=0.02)
    assert (light_grey < 0.8 * white).all()


def test_a_gain_map_beyond_what_the_file_calls_its_range_keeps_its_light(tmp_path):
    fields = {"GainMapMax": (2.0,), "HDRCapacityMax": (1.0,)}
    light = _light(ultra_hdr(tmp_path / "p.jpg", (1.0, 1.0, 1.0), **fields), tmp_path)

    assert light[0] == pytest.approx(4, rel=0.02)


@pytest.mark.parametrize(
    "fields", [{"GainMapMax": (2.0,), "Gamma": (0.0,)}, {"GainMapMax": ("much",)}]
)
def test_a_gain_map_with_invalid_fields_leaves_the_standard_picture(tmp_path, fields):
    prepared = prepare_photo_source(ultra_hdr(tmp_path / "p.jpg", (1.0,), **fields), tmp_path)

    assert not prepared.has_gain_map


@pytest.mark.parametrize("transfer", [HdrTransfer.PQ, HdrTransfer.HLG])
def test_a_photo_in_wide_colour_has_the_same_colours_in_an_hdr_film(sample, tmp_path, transfer):
    plain = with_one_gain(sample, tmp_path / "plain.jpg")
    wide = with_one_gain(sample, tmp_path / "wide.jpg", p3=True)

    def still(photo: Path) -> np.ndarray:
        made = photo_pipeline.film_still(photo, (400, 400), tmp_path, film_transfer=transfer)
        assert made is not None
        return made.pixels.astype(np.float64) / 65535

    # Its daisies are red, orange and pink: read as sRGB, those would be paler.
    apart = np.abs(still(wide) - still(plain))
    assert np.percentile(apart, 99) < 0.012


@pytest.mark.parametrize("short_by", [0, 60, 720])
def test_a_photo_whose_index_ends_too_early_keeps_its_gain_map(tmp_path, short_by):
    gains = (0.35, 0.35, 0.35)
    photo = ultra_hdr(tmp_path / "p.jpg", gains, **_PLAIN)
    light = _light(with_an_index(photo, tmp_path / "i.jpg", short_by=short_by), tmp_path)

    assert light == pytest.approx(asked_light(gains, _PLAIN), rel=0.02)


def _without_its_gain_map(path: Path) -> Path:
    """What an app leaves that saves the photo again and keeps its XMP."""
    data = ultra_hdr(path, (1.0,)).read_bytes()
    path.write_bytes(data[: data.rindex(b"\xff\xd8\xff")])
    return path


def _with_half_a_gain_map(path: Path) -> Path:
    data = ultra_hdr(path, (1.0,), GainMapMax=(2.0,)).read_bytes()
    path.write_bytes(data[:-40])
    return path


_UNREADABLE = ["photo rendered in SDR: its gain map could not be read"]


# A file whose gain map is gone will never have one: its standard picture is the right result, so
# the clip counts as finished and isn't made again in every run.
@pytest.mark.parametrize(
    ("damaged", "fallbacks"), [(_without_its_gain_map, []), (_with_half_a_gain_map, _UNREADABLE)]
)
def test_a_gain_map_that_cannot_be_read_is_said_in_the_log(tmp_path, caplog, damaged, fallbacks):
    photo = damaged(tmp_path / "somebody.jpg")
    with watching_fallbacks() as noted, caplog.at_level("WARNING"):
        prepared = prepare_photo_source(photo, tmp_path)

    assert not prepared.has_gain_map
    [said] = [record.getMessage() for record in caplog.records]
    assert "gain map" in said
    assert "somebody" not in said and str(tmp_path) not in said
    assert noted == fallbacks


def test_a_photo_without_a_gain_map_says_nothing(tmp_path, caplog):
    Image.new("RGB", (100, 80), "red").save(tmp_path / "plain.jpg")
    prepare_photo_source(tmp_path / "plain.jpg", tmp_path)

    assert not caplog.records
