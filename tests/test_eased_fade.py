"""A card's fades follow their curve frame by frame."""

import subprocess

import numpy as np

from immich_memories.titles.cpu_video import _eased_fade


def test_an_eased_fade_moves_a_little_on_every_frame():
    graph = f"color=white:s=16x16:r=30:d=2,format=rgba,{_eased_fade(0.5, 1.0)},alphaextract"
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", graph]
        + ["-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    )
    shown = np.frombuffer(done.stdout, np.uint8).reshape(-1, 256).mean(axis=1) / 255
    at = np.clip((np.arange(len(shown)) / 30 - 0.5) / 1.0, 0, 1)

    # Snapped to whole frames, the eased time was up to 3.5% off and every other step doubled.
    assert len(shown) == 60
    np.testing.assert_allclose(shown, at * at * (3 - 2 * at), atol=0.006)
