"""How HDR light is shown on an ordinary screen: one curve per HDR standard (#3445).

HLG describes the scene, and BT.2100 says how a screen shows it: scene light to the power of a
system gamma that falls with the screen's peak. An ordinary screen's 100 nits give 0.85, and
nothing is clipped or squeezed. An iPhone's Dolby Vision video is HLG underneath.

PQ describes nits on a mastering screen. BT.2390 leaves them alone up to about 90 nits and rolls
the rest off, so that 1000 nits land where 203, HDR's reference white, would have been white.

macOS shows both this way on a standard display. One Hable curve from 100 nits did both jobs
before: phone videos came out lighter than photos of the same moment. FFmpeg's `tonemap` filter
and the GPU shader (`gpu_transfer`) both take their numbers from here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# BT.2100, table 5, note 5f: the system gamma of a screen, and what zimg applies (1000 nits).
_HLG_GAMMA = 1.2
_SDR_SCREEN_NITS = 100
_HLG_ON_SDR = _HLG_GAMMA * 1.111 ** math.log2(_SDR_SCREEN_NITS / 1000)
_PEAK_NITS = 1000


@dataclass(frozen=True)
class SdrCurve:
    """A `tonemap` curve on the largest channel, with the light that counts as 1."""

    white_nits: float
    name: str
    parameter: float

    @property
    def peak(self) -> float:
        return _PEAK_NITS / self.white_nits

    @property
    def filter(self) -> str:
        """FFmpeg's CPU filter. The peak is given, or metadata would pick a curve per clip."""
        return (
            f"tonemap=tonemap={self.name}:param={self.parameter:.6f}:peak={self.peak:.6f}:desat=0"
        )

    @property
    def shader(self) -> list[str]:
        """The same maths as GLSL statements on `rgb`."""
        largest = "float sig = max(max(rgb.r, max(rgb.g, rgb.b)), 1e-6);"
        if self.name == "gamma":
            power = f"pow(sig / {self.peak:.10f}, {1 / self.parameter:.10f})"
            return [largest, f"rgb *= {power} / sig;"]
        knee, peak = self.parameter, self.peak
        a = -knee * knee * (peak - 1) / (knee * knee - 2 * knee + peak)
        b = (knee * knee - 2 * knee * peak + peak) / (peak - 1)
        gain = (b * b + 2 * b * knee + knee * knee) / (b - a)
        rolled = f"{gain:.10f} * (sig + {a:.10f}) / (sig + {b:.10f})"
        return [largest, f"if (sig > {knee:.10f}) rgb *= ({rolled}) / sig;"]


# WHY 1 nit: `gamma` turns into a straight line below 0.05, which must stay under any real shadow.
_HLG = SdrCurve(white_nits=1, name="gamma", parameter=_HLG_GAMMA / _HLG_ON_SDR)
# WHY mobius at 0.55: `tonemap` has no BT.2390. This stays within 4 of its 219 steps, 1 on average.
_PQ = SdrCurve(white_nits=203, name="mobius", parameter=0.55)


def sdr_curve(source: str) -> SdrCurve:
    """The curve for an "hlg" or "pq" source."""
    return _PQ if source == "pq" else _HLG
