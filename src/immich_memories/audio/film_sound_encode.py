"""Encode a film's sound to AAC without a crack on its sharp hits.

A mix leaves its limiter at -2 dB, but AAC keeps only something close to it, and FFmpeg's encoder
could miss a sharp hit by almost its whole level: one drum hit came out anywhere from -4 to +4 dB,
by chance. Its default search and the two tools that rebuild sound instead of keeping it (noise
and intensity substitution) did most of that, so they are off, and 256 kbit/s pays for them: the
result is closer to the mix at every pitch.

What is left is heard rather than guessed: the finished sound is decoded, and a moment still over
the ceiling is turned down for a few hundredths of a second, in that place only.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from immich_memories.audio.audio_decode import audio_timeout
from immich_memories.delivery_timestamp import CARRY_CONTAINER_METADATA

logger = logging.getLogger(__name__)

FILM_SOUND_ENCODER = ("-c:a", "aac", "-aac_coder", "fast", "-aac_pns", "0", "-aac_is", "0")
FILM_SOUND_BITRATE = "256k"

# Decibels of true peak no film goes over, as streaming services ask for AAC.
PEAK_CEILING_DB = -1.0
_TRIES = 4
# A turned-down moment lands this far under the ceiling: the next encode is off by a little too.
_MARGIN_DB = 0.5
# Seconds a dip holds on each side of its peak, and takes to get there and back.
_HOLD, _RAMP = 0.02, 0.04
_PEAK = "lavfi.astats.Overall.Peak_level"


def encode_within_peak(render: Callable[[str], None], output: Path, seconds: float) -> None:
    """Have ``render`` write ``output``, again with its too loud moments turned down if it has any.

    ``render`` gets the filter to end its sound with: empty the first time, and for almost every
    film the only time.
    """
    dips: dict[float, float] = {}
    for attempt in range(_TRIES):
        render(_dip_filter(dips))
        loud = loud_moments(output, seconds)
        if not loud:
            return
        if attempt == _TRIES - 1:
            logger.warning("The film's sound still peaks at %.1f dB in places", max(loud.values()))
            return
        logger.info("Turning %d too loud moment(s) of the film's sound down", len(loud))
        for at, peak in loud.items():
            near = next((known for known in dips if abs(known - at) <= _HOLD), at)
            dips[near] = dips.get(near, 0.0) + peak - PEAK_CEILING_DB + _MARGIN_DB


def loud_moments(film: Path, seconds: float) -> dict[float, float]:
    """The moments whose true peak is over the ceiling, and how high it is, in decibels."""
    # Four times the rate shows the peaks between two samples. Read by FFmpeg's own clock:
    # counted in samples, a film's sound can be a few hundredths of a second off.
    listen = (
        "aresample=192000,asetnsamples=n=2048:p=0,"
        "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,"
        f"ametadata=mode=print:key={_PEAK}:function=greater:value={PEAK_CEILING_DB}:file=-"
    )
    heard = subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-i", str(film), "-vn", "-af", listen, "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=audio_timeout(seconds),
    ).stdout
    loud: dict[float, float] = {}
    for at, peak in re.findall(rf"pts_time:([\d.]+)\n{re.escape(_PEAK)}=([-\d.]+)", heard):
        middle, level = float(at) + 1024 / 192000, float(peak)
        # One hit reaches over a few of these blocks: its highest one stands for it.
        near = next((known for known in loud if abs(known - middle) <= _HOLD), None)
        if near is None:
            loud[middle] = level
        elif level > loud[near]:
            del loud[near]
            loud[middle] = level
    return loud


def _dip_filter(dips: dict[float, float]) -> str:
    if not dips:
        return ""
    lower = "+".join(
        f"{decibels:.2f}*clip(({_HOLD + _RAMP}-abs(t-{at:.4f}))/{_RAMP},0,1)"
        for at, decibels in sorted(dips.items())
    )
    # FFmpeg sets the volume once per block of samples: 1 ms blocks make the dip a slope.
    return f",asetnsamples=n=48:p=0,volume=eval=frame:volume='pow(10,-({lower})/20)'"


def put_sound_on_film(video: Path, graph: str, output: Path, seconds: float) -> None:
    """Write ``video`` with the sound ``graph`` makes from it, its picture untouched.

    ``graph`` ends in the finished mix, without a label of its own.
    """

    def render(dip: str) -> None:
        subprocess.run(  # noqa: S603
            [
                "ffmpeg",
                "-y",
                "-i",
                str(video),
                "-filter_complex",
                f"{graph}{dip}[mixed]",
                "-map",
                "0:v",
                "-map",
                "[mixed]",
                "-c:v",
                "copy",
                *FILM_SOUND_ENCODER,
                "-b:a",
                FILM_SOUND_BITRATE,
                *CARRY_CONTAINER_METADATA,
                str(output),
            ],
            capture_output=True,
            check=True,
            timeout=audio_timeout(seconds),
        )

    encode_within_peak(render, output, seconds)
