"""Depth supplied by a portrait-mode HEIC."""

from pathlib import Path

import numpy as np
import pi_heif  # type: ignore[import-untyped]
from PIL import ImageOps

__all__ = ["own_depth"]


def _upright(picture: pi_heif.HeifFile, depth: pi_heif.HeifDepthImage) -> np.ndarray | None:
    width, height = picture.size
    columns, rows = depth.size
    orientation = pi_heif.set_orientation(picture.info.copy())
    # libheif applies each item's own transform, but doesn't report whether
    # the depth item had one. A mirror, half-turn or square leaves no clue.
    if orientation is not None and (
        orientation not in (5, 6, 7, 8) or width == height or columns == rows
    ):
        return None
    if (width > height) == (columns > rows):
        return np.asarray(depth)
    if orientation is None:
        return None
    # Only the main image was turned. Give its EXIF turn to the depth item too.
    image = depth.to_pillow()
    image.getexif()[274] = orientation
    return np.asarray(ImageOps.exif_transpose(image))


def own_depth(path: Path) -> np.ndarray | None:
    """Return the photo's upright depth map, 0 far to 1 near, or None if unusable."""
    try:
        if pi_heif.get_file_mimetype(path) != "image/heic":
            return None
        picture = pi_heif.open_heif(path)
        maps = picture.info.get("depth_images", ())
        if len(maps) != 1 or max(maps[0].size) < 256:
            return None
        depth = maps[0]
        kind = depth.info.get("metadata", {}).get("representation_type")
        types = pi_heif.HeifDepthRepresentationType
        if kind not in (types.UNIFORM_INVERSE_Z, types.UNIFORM_DISPARITY, types.UNIFORM_Z):
            return None
        pixels = _upright(picture, depth)
    except (
        OSError,
        EOFError,
        ValueError,
        SyntaxError,
        RuntimeError,
        LookupError,
        TypeError,
        AttributeError,
    ):
        return None

    if pixels is None or pixels.ndim != 2 or not pixels.size or pixels.dtype.kind != "u":
        return None

    values = pixels.astype(np.float32) / np.iinfo(pixels.dtype).max
    low, high = np.percentile(values, [10, 90])
    if high - low < 0.25:
        return None
    return 1 - values if kind == types.UNIFORM_Z else values
