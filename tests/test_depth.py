"""Depth stays registered to the photograph, whichever way round the phone held it."""

import numpy as np
import pytest
from PIL import Image, ImageOps

from immich_memories.photos.animator import prepare_photo_source
from immich_memories.photos.depth import own_depth
from tests.iphone_photo import depth_photo, iphone_photo


def _square(near=255, width=256):
    image = Image.new("L", (width, 160), 0)
    image.paste(near, (16, 16, 96, 96))
    return image


@pytest.mark.parametrize("representation", [0, 1, 2], ids=["inverse-Z", "disparity", "Z"])
def test_the_near_square_is_one_and_the_background_zero(tmp_path, representation):
    square = _square()
    encoded = ImageOps.invert(square) if representation == 2 else square
    path = depth_photo(
        tmp_path / "portrait.heic", square.convert("RGB"), encoded, representation=representation
    )
    depth = own_depth(path)

    assert depth is not None
    assert depth.dtype.kind == "f"
    assert depth.shape == (160, 256)
    assert 0 <= depth.min() <= depth.max() <= 1
    assert depth[50, 50] > 0.99
    assert depth[50, 210] < 0.01


@pytest.mark.parametrize("orient_depth", [False, True])
@pytest.mark.parametrize("orientation", [5, 6, 7, 8])
def test_exif_turns_the_map_with_the_picture_exactly_once(tmp_path, orientation, orient_depth):
    square = _square()
    path = depth_photo(
        tmp_path / "turned.heic",
        square.convert("RGB"),
        square,
        orientation=orientation,
        orient_depth=orient_depth,
    )
    prepared = prepare_photo_source(path, tmp_path)
    with Image.open(prepared.path) as photo:
        upright = np.asarray(photo.convert("L"))
    assert upright.shape == (256, 160)
    if orientation == 6:
        assert upright[50, 110] > 240
    depth = own_depth(path)

    assert depth is not None
    np.testing.assert_array_equal(depth > 0.5, upright > 128)


@pytest.mark.parametrize("orientation", [2, 3, 4, 6])
def test_ambiguous_mirror_half_turn_or_square_rotation_keeps_plain_motion(tmp_path, orientation):
    square = _square()
    if orientation == 6:
        square = square.resize((256, 256))
    path = depth_photo(
        tmp_path / "ambiguous.heic", square.convert("RGB"), square, orientation=orientation
    )
    assert own_depth(path) is None


def test_ten_bit_depth_uses_the_full_decoded_range(tmp_path):
    depth = Image.fromarray(np.asarray(_square(), dtype=np.uint16) * 257)
    path = depth_photo(tmp_path / "deep.heic", _square().convert("RGB"), depth)
    values = own_depth(path)
    assert values is not None
    assert 0.99 < values[50, 50] <= 1
    assert values[50, 200] < 0.01


def test_ordinary_photos_and_unreadable_files_have_no_depth(tmp_path):
    picture = _square().convert("RGB")
    jpeg = tmp_path / "plain.jpg"
    picture.save(jpeg)
    heic = iphone_photo(tmp_path / "gain.heic", picture, _square())
    truncated = tmp_path / "short.heic"
    truncated.write_bytes(heic.read_bytes()[:64])

    assert own_depth(jpeg) is None
    assert own_depth(heic) is None
    assert own_depth(truncated) is None
    assert own_depth(tmp_path / "missing.heic") is None


@pytest.mark.parametrize("near", [0, 63])
def test_flat_or_too_little_depth_range(tmp_path, near):
    depth = _square(near)
    if near:
        # A few full-range pixels must not rescue a map below the percentile cutoff.
        depth.paste(255, (0, 0, 8, 8))
    path = depth_photo(tmp_path / "flat.heic", _square().convert("RGB"), depth)
    assert own_depth(path) is None


def test_missing_representation_does_not_guess_which_side_is_near(tmp_path):
    path = depth_photo(
        tmp_path / "unknown.heic", _square().convert("RGB"), _square(), representation=None
    )
    assert own_depth(path) is None


def test_wrong_axes_without_exif_cannot_be_aligned(tmp_path):
    turned = _square().transpose(Image.Transpose.ROTATE_90)
    path = depth_photo(tmp_path / "sideways.heic", _square().convert("RGB"), turned)
    assert own_depth(path) is None


def test_minimum_size_and_range_are_measured_on_the_depth_image(tmp_path):
    picture = _square().convert("RGB").resize((512, 320))
    small = depth_photo(tmp_path / "small.heic", picture, _square(width=255))
    enough = depth_photo(tmp_path / "enough.heic", picture, _square(near=64))

    assert own_depth(small) is None
    depth = own_depth(enough)
    assert depth is not None
    assert depth[50, 50] == pytest.approx(64 / 255)
