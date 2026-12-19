"""Integration tests for photo animation renderer.

Tests render_ken_burns_streaming with real numpy image data. No mocks.

Run: make test-integration-photos
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from immich_memories.photos.renderer import (
    KenBurnsParams,
    render_ken_burns_streaming,
)

pytestmark = [pytest.mark.integration]

VP_W, VP_H = 640, 360


@pytest.fixture(scope="module")
def landscape_img():
    """1600x900 landscape image with a gradient and center circle."""
    img = np.zeros((900, 1600, 3), dtype=np.float32)
    for x in range(1600):
        img[:, x, 0] = 0.6 * (x / 1600)
    for y in range(900):
        img[y, :, 1] = 0.4 * (y / 900)
    img[:, :, 2] = 0.3
    cv2.circle(img, (800, 450), 100, (0.9, 0.9, 0.1), -1)
    return img


@pytest.fixture(scope="module")
def portrait_img():
    """900x1600 portrait image with a vertical gradient."""
    img = np.zeros((1600, 900, 3), dtype=np.float32)
    for y in range(1600):
        img[y, :, 0] = 0.5 * (y / 1600)
    img[:, :, 1] = 0.3
    img[:, :, 2] = 0.2
    cv2.circle(img, (450, 800), 80, (0.1, 0.8, 0.3), -1)
    return img


# ---- Ken Burns ----


class TestKenBurns:
    def test_frame_count_matches_duration(self, landscape_img):
        """Frame count should equal fps * duration."""
        params = KenBurnsParams(fps=30, duration=2.0)
        frames = list(render_ken_burns_streaming(landscape_img, VP_W, VP_H, params))
        assert len(frames) == 60

    def test_frame_dimensions_match_viewport(self, landscape_img):
        """Every frame should match the requested viewport size."""
        params = KenBurnsParams(fps=30, duration=1.0)
        frames = list(render_ken_burns_streaming(landscape_img, VP_W, VP_H, params))
        for f in frames:
            assert f.shape == (VP_H, VP_W, 3)

    def test_zoom_produces_different_first_and_last(self, landscape_img):
        """Zoom animation should make first and last frames visually different."""
        params = KenBurnsParams(zoom_start=1.0, zoom_end=1.15, fps=30, duration=2.0)
        frames = list(render_ken_burns_streaming(landscape_img, VP_W, VP_H, params))
        diff = np.abs(frames[0].astype(float) - frames[-1].astype(float)).mean()
        assert diff > 0.001, "Zoom should produce visibly different start/end frames"

    def test_streaming_frame_shape(self, landscape_img):
        """Each streamed frame should have correct dimensions."""
        params = KenBurnsParams(fps=30, duration=0.5)
        for frame in render_ken_burns_streaming(landscape_img, VP_W, VP_H, params):
            assert frame.shape == (VP_H, VP_W, 3)
            break  # Check just the first to save time

    def test_portrait_in_landscape_viewport(self, portrait_img):
        """Portrait photo in landscape viewport should still produce correct shape."""
        params = KenBurnsParams(fps=30, duration=1.0)
        frames = list(render_ken_burns_streaming(portrait_img, VP_W, VP_H, params))
        assert len(frames) == 30
        assert frames[0].shape == (VP_H, VP_W, 3)
