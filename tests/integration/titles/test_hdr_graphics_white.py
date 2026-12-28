"""Title text must not exceed HLG graphics white in an HDR run.

#506: graphics drawn at full white sit above the diffuse white of the picture
behind them, so on an HDR display the title glows instead of reading as paper
white. The measured ceiling is 0xBF — plain white lands at 872/1023 in the
10-bit pipe, ceilinged it lands at 721. The per-clip captions already do this
(processing/clip_caption.py:39); the title stack did not.

Run: make test-integration-titles
"""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ["IMMICH_FORCE_CPU"] = "1"

from immich_memories.titles.colors import HDR_GRAPHICS_WHITE  # noqa: E402
from immich_memories.titles.kernels import KERNELS_AVAILABLE, init_kernels  # noqa: E402
from immich_memories.titles.renderer_kernels import (  # noqa: E402
    KernelTitleConfig,
    KernelTitleRenderer,
)

requires_kernels = pytest.mark.skipif(
    not KERNELS_AVAILABLE, reason="no kernel library wheel for this platform"
)
pytestmark = [pytest.mark.integration]

_CEILING = HDR_GRAPHICS_WHITE / 255.0

# Quantisation and the renderer's own blending cost a code value or two; this is
# about a 25% difference in level, not about the last bit.
_TOLERANCE = 0.01


@pytest.fixture(scope="module")
def _kernels_on_cpu():
    if not KERNELS_AVAILABLE:
        pytest.skip("no kernel library wheel for this platform")
    backend = init_kernels()
    assert backend is not None
    return backend


def _config(*, hdr: bool) -> KernelTitleConfig:
    return KernelTitleConfig(
        width=320,
        height=180,
        fps=10.0,
        duration=3.5,
        # A near-black background so the brightest pixel in the frame is text
        # and nothing else — no bokeh, no gradient ramp to confuse the peak.
        bg_color1="#0A0A0A",
        bg_color2="#0A0A0A",
        enable_bokeh=False,
        blur_radius=3,
        use_sdf_text=False,
        text_color="#FFFFFF",
        hdr=hdr,
    )


def _peak_level(hdr: bool) -> float:
    """Brightest pixel in a fully-faded-in title frame, as a fraction of full scale."""
    renderer = KernelTitleRenderer(_config(hdr=hdr))
    # 1.5s in: past the 0.6s fade-in, well before the fade-out.
    frame = renderer.render_frame(15, "Title", "Subtitle")
    full_scale = 65535.0 if hdr else 255.0
    return float(frame.max()) / full_scale


@requires_kernels
def test_sdr_title_text_still_reaches_full_white(_kernels_on_cpu) -> None:
    """Control: the ceiling is an HDR-only concession, not a global dimmer."""
    peak = _peak_level(hdr=False)

    assert peak > _CEILING + _TOLERANCE, (
        f"SDR text peaked at {peak:.3f} — the ceiling leaked into SDR output"
    )


@requires_kernels
def test_hdr_title_text_stays_at_or_below_graphics_white(_kernels_on_cpu) -> None:
    peak = _peak_level(hdr=True)

    assert peak <= _CEILING + _TOLERANCE, (
        f"HDR title text peaked at {peak:.3f} of full scale, above HLG graphics "
        f"white ({_CEILING:.3f}) — it will glow on an HDR display"
    )


@requires_kernels
def test_the_hdr_frame_still_has_readable_text(_kernels_on_cpu) -> None:
    """The ceiling must dim the text, not erase it."""
    renderer = KernelTitleRenderer(_config(hdr=True))
    frame = renderer.render_frame(15, "Title", "Subtitle")

    background = float(np.median(frame)) / 65535.0
    peak = float(frame.max()) / 65535.0

    assert peak - background > 0.3, (
        f"text ({peak:.3f}) barely stands out from the background ({background:.3f})"
    )


def _pil_peak(hdr: bool) -> float:
    """Brightest pixel of a PIL-rendered title, as a fraction of full scale.

    The PIL renderer is the fallback used where the kernel library is unavailable: a
    CPU-only deployment renders every title through it, and `title_color_filter`
    still maps its output into HLG, so the glow reproduces there too.
    """
    from immich_memories.titles.renderer_pil import RenderSettings, TitleRenderer
    from immich_memories.titles.styles import TitleStyle

    style = TitleStyle(name="probe", background_type="solid", background_colors=["#0A0A0A"])
    settings = RenderSettings(
        width=320, height=180, fps=10.0, duration=3.5, animated_background=False, hdr=hdr
    )
    frame = np.array(TitleRenderer(style, settings).render_frame("Title", "Subtitle", 30))
    return float(frame.max()) / 255.0


def test_pil_fallback_pulls_hdr_text_down_from_full_white() -> None:
    """The PIL path composites text with a 'screen' blend over the background,
    which lifts the result a few levels back up — measured 193/255 on this
    near-black background against a ceiling of 191. So this asserts the drop is
    real and lands near the ceiling, not that it hits it exactly."""
    sdr_peak = _pil_peak(hdr=False)
    hdr_peak = _pil_peak(hdr=True)

    assert sdr_peak > 0.99, f"SDR text no longer reaches full white ({sdr_peak:.3f})"
    assert hdr_peak < 0.80, (
        f"HDR text peaked at {hdr_peak:.3f} — still glowing above graphics white"
    )
    assert hdr_peak > 0.6, f"HDR text at {hdr_peak:.3f} is dimmer than the ceiling asked for"
