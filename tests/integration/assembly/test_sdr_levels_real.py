"""HDR video keeps the levels its own standard gives it on an ordinary screen (#3445)."""

from __future__ import annotations

import math
import subprocess

import numpy as np
import pytest

from immich_memories.processing.hdr_utilities import (
    check_zscale_available,
    get_hdr_conversion_filter,
)
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

_TRANSFER = {"hlg": "arib-std-b67", "pq": "smpte2084"}


def _luma(light: float) -> float:
    """Limited-range luma on sRGB's scale, the photos' own, of light from black (0) to white (1)."""
    light = min(light, 1.0)
    return 16 + 219 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055)


def _hlg_on_a_100_nit_screen(code: int) -> float:
    """BT.2100: scene light, then the system gamma its Note 5f gives a 100-nit screen."""
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    signal = (code - 64) / 876
    scene = signal**2 / 3 if signal <= 0.5 else (math.exp((signal - c) / a) + b) / 12
    return _luma(scene ** (1.2 * 1.111 ** math.log2(100 / 1000)))


def _pq_rolled_off(code: int) -> float:
    """BT.2390's roll-off from a 1000-nit master to 203 nits, HDR's reference white."""
    m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875

    def encode(nits: float) -> float:
        y = (nits / 10000) ** m1
        return ((c1 + c2 * y) / (1 + c3 * y)) ** m2

    def decode(signal: float) -> float:
        y = signal ** (1 / m2)
        return 10000 * (max(y - c1, 0) / (c2 - c3 * y)) ** (1 / m1)

    signal = min((code - 64) / 876 / encode(1000), 1.0)
    white = encode(203) / encode(1000)
    knee = 1.5 * white - 0.5
    if signal > knee:
        t = (signal - knee) / (1 - knee)
        signal = (
            (2 * t**3 - 3 * t**2 + 1) * knee
            + (t**3 - 2 * t**2 + t) * (1 - knee)
            + (3 * t**2 - 2 * t**3) * white
        )
    return _luma(decode(signal * encode(1000)) / 203)


def _converted_grey(source: str, code: int) -> int:
    if not check_zscale_available():
        pytest.skip("the tone map needs zscale")
    chain = get_hdr_conversion_filter(source, "sdr").removeprefix(",")
    picture = (
        f"color=black:s=64x64:r=1,format=yuv420p10le,geq=lum={code}:cb=512:cr=512,"
        "setparams=range=tv:color_primaries=bt2020:colorspace=bt2020nc"
        f":color_trc={_TRANSFER[source]}"
    )
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", picture, "-frames:v", "1"]
        + ["-vf", chain, "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    return int(np.median(np.frombuffer(raw, np.uint8)[: 64 * 64]))


@pytest.mark.parametrize("code", [64, 100, 250, 397, 502, 600, 721, 800, 870, 940])
def test_hlg_greys_land_where_the_hlg_standard_puts_them(code):
    assert _converted_grey("hlg", code) == pytest.approx(_hlg_on_a_100_nit_screen(code), abs=2)


@pytest.mark.parametrize("code", [64, 250, 397, 450, 573, 650, 700, 723])
def test_pq_greys_follow_the_itu_roll_off(code):
    # WHY 4: FFmpeg's `tonemap` has no BT.2390 curve; its mobius stays this close to it.
    assert _converted_grey("pq", code) == pytest.approx(_pq_rolled_off(code), abs=4)
