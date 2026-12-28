"""A caption laid over a shot as an image leaves the picture around it at the film's own depth."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from immich_memories.processing.clip_caption import ClipCaption, caption_filters, caption_font_path

_WIDE, _HIGH = 640, 360


def _decoded(*filters: str) -> np.ndarray:
    """The luma of one 10-bit frame that climbs a code every few pixels, behind these filters."""
    source = f"color=black:size={_WIDE}x{_HIGH}:rate=30:duration=0.1,format=yuv420p10le"
    ramp = "geq=lum='300+X/4':cb=512:cr=512"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-frames:v", "1"]
    command += ["-vf", ",".join([ramp, *filters]), "-pix_fmt", "yuv420p10le"]
    raw = subprocess.run(  # noqa: S603
        [*command, "-f", "rawvideo", "-"], check=True, capture_output=True
    ).stdout
    return np.frombuffer(raw, "<u2")[: _WIDE * _HIGH].reshape(_HIGH, _WIDE).astype(int)


@pytest.mark.parametrize("fades", [(0, 0), (8, 8)], ids=["still", "fading"])
def test_a_caption_image_keeps_an_hdr_picture_at_ten_bits(fades: tuple[int, int]):
    filters = caption_filters(
        ClipCaption(place="Lisbon", date="Sunday 10"), _WIDE, _HIGH, is_hdr=True,
        font_path=caption_font_path(), frame_window=(0, 30), drawtext=False, fades=fades,
    )  # fmt: skip
    assert len(filters) == 2, "both captions are images here"
    plain, captioned = _decoded(), _decoded(*filters)

    # Half-way down, far from both captions.
    middle = slice(_HIGH * 2 // 5, _HIGH * 3 // 5)
    assert len(np.unique(plain[middle] % 4)) == 4, "the picture has detail 8 bits can't hold"
    np.testing.assert_array_equal(captioned[middle], plain[middle])
    if not any(fades):
        assert np.abs(captioned - plain).max() > 200, "the captions are there"
