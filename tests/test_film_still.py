"""A group's pictures are read whole, upright and in the film's colour, or not at all."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.photos import photo_pipeline
from immich_memories.photos.photo_pipeline import film_still
from immich_memories.processing.assembly_config import standalone_assembly_encoding_plan
from immich_memories.processing.hdr_utilities import HdrTransfer


@pytest.mark.parametrize(
    ("made", "shown"),
    [((600, 1200), (300, 600)), ((1200, 600), (600, 300)), ((900, 900), (600, 600))],
)
def test_a_picture_keeps_its_shape_and_fits_the_box(tmp_path, made, shown) -> None:
    path = tmp_path / "picture.jpg"
    cv2.imwrite(str(path), np.full((*made, 3), (40, 90, 200), np.uint8))

    still = film_still(path, (600, 600), tmp_path, film_transfer=HdrTransfer.NONE)

    assert still is not None
    height, width = still.pixels.shape[:2]
    assert height / width == pytest.approx(shown[0] / shown[1], abs=0.01)
    assert max(height, width) <= 600


def test_a_file_that_is_not_a_picture_is_a_read_error(tmp_path) -> None:
    path = tmp_path / "picture.jpg"
    path.write_bytes(b"not a picture")

    with pytest.raises(OSError):
        film_still(path, (600, 600), tmp_path, film_transfer=HdrTransfer.NONE)


@pytest.mark.parametrize("exact", [True, False])
def test_frames_of_an_exact_length_are_not_held_back(tmp_path, monkeypatch, exact) -> None:
    asked = []
    monkeypatch.setattr(
        photo_pipeline,
        "write_frames_to_ffmpeg",
        lambda cmd, _frames: (asked.append(cmd), (0, ""))[1],
    )

    photo_pipeline.encode_rgb_frames(
        list, tmp_path / "a.mp4", standalone_assembly_encoding_plan(), pix_fmt="rgb24",
        vf="null", size=(64, 48), fps=30, seconds=1.0, exact=exact,
    )  # fmt: skip

    # A photo's length may be off its frames by a part of one, so there the shorter one ends it.
    assert ("-shortest" in asked[0]) is not exact
