"""Finish a film's sound: every film equally loud, and encoded without a crack on its sharp hits.

One gain on the whole mix brings it to the loudness streaming services play at. Nothing in it
gets closer together or further apart: speech, music and quiet passages keep their distances.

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
from tempfile import TemporaryDirectory

from immich_memories.audio.audio_decode import audio_timeout
from immich_memories.delivery_timestamp import CARRY_CONTAINER_METADATA
from immich_memories.processing.ffmpeg_runner import audio_file_source

logger = logging.getLogger(__name__)

FILM_SOUND_ENCODER = ("-c:a", "aac", "-aac_coder", "fast", "-aac_pns", "0", "-aac_is", "0")
FILM_SOUND_BITRATE = "256k"

# The loudness of every finished film (ITU-R BS.1770), in LUFS.
FILM_LOUDNESS = -14.0
# What is quieter than this counts as silence there, and is left out of the measurement.
_SILENCE = -70.0
# Leave recordings this quiet at their own level. Normalising them brings up the hiss.
RECORDING_FLOOR = -60.0

# #1954: a FULL-tier film's 4-stem amix (normalize=0, so it can clip) only had
# a 0.95 sample-peak limiter ahead of AAC encoding (-0.45 dBFS of headroom).
# AAC reconstruction rings past a limiter that only capped sample peaks, so the
# decoded file measured +1.73 dBFS. Oversampling before the limiter approximates
# a true-peak limit, and -2 dBFS leaves room for the encoder's own overshoot.
_FINAL_MIX_CEILING_DB = -2.0


def final_mix_safety_filter(ceiling_db: float = _FINAL_MIX_CEILING_DB) -> str:
    """FFmpeg filter fragment: a true-peak-safe ceiling for a finished mix.

    Every finished sound must pass through this before the AAC encode — chain it in with no input/output labels of its own.

    WHY latency=1: alimiter's lookahead otherwise delays every sample by its
    own buffer without reporting it, so a transition that happens at 1.000s
    landed at 1.004958s measured — audible drift on hard cuts. latency=1
    compensates the delay (FFmpeg >=5.0; this project's floor is 5.1).
    """
    limit = 10 ** (ceiling_db / 20)
    return (
        f"aresample=192000,alimiter=limit={limit:.4f}:level=disabled:attack=5:release=50:"
        "latency=1,aresample=48000"
    )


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


def put_sound_on_film(
    video: Path, graph: str, output: Path, seconds: float, *, at_usual_volume: str | None = None
) -> None:
    """Write ``video`` with the sound ``graph`` makes from it, its picture untouched.

    ``graph`` ends in the mix, without a label of its own. The finished sound is as loud as every
    other film's, and exactly ``seconds`` long.

    ``at_usual_volume`` is the same mix with the music at the volume it has when nobody sets one.
    That one is brought to the loudness of a film, so music somebody turned down stays down, and
    the videos' own sound plays as loud as it would have.
    """
    with TemporaryDirectory(prefix=".mix-", dir=output.parent) as folder:
        mix = Path(folder) / "mix.wav"
        loudness = _mix(video, at_usual_volume or graph, mix, seconds)
        if at_usual_volume not in (None, graph):
            _mix(video, graph, mix, seconds)
        gain = _gain_to_film_loudness(loudness)

        def render(dip: str) -> None:
            finish = (
                f"{audio_file_source(mix)},volume={gain:.2f}dB,{final_mix_safety_filter()},"
                f"apad=whole_dur={seconds},atrim=0:{seconds}{dip}[finished]"
            )
            subprocess.run(  # noqa: S603
                [
                    *("ffmpeg", "-y", "-i", str(video), "-filter_complex", finish),
                    *("-map", "0:v", "-map", "[finished]", "-c:v", "copy"),
                    *(*FILM_SOUND_ENCODER, "-b:a", FILM_SOUND_BITRATE),
                    *(*CARRY_CONTAINER_METADATA, str(output)),
                ],
                capture_output=True,
                check=True,
                timeout=audio_timeout(seconds),
            )

        encode_within_peak(render, output, seconds)


def _mix(video: Path, graph: str, mix: Path, seconds: float) -> float:
    """Write what ``graph`` makes from ``video``, uncompressed, and measure how loud it is."""
    # Floating point: a mix goes over full level until its gain and its limiter have been there.
    heard = subprocess.run(  # noqa: S603
        [
            *("ffmpeg", "-nostats", "-y", "-i", str(video)),
            *("-filter_complex", f"{graph},ebur128=framelog=quiet[mixed]", "-map", "[mixed]"),
            *("-ar", "48000", "-c:a", "pcm_f32le", "-rf64", "auto", str(mix)),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=audio_timeout(seconds),
    ).stderr
    measured = re.findall(r"\bI:\s+(-?[\d.]+) LUFS", heard)
    if not measured:
        raise ValueError("FFmpeg did not say how loud the mix is")
    return float(measured[-1])


def _gain_to_film_loudness(loudness: float) -> float:
    """The decibels between a mix and the loudness of a film; none where all of it is silence."""
    if loudness <= _SILENCE:
        return 0.0
    logger.info("The mix is at %.1f LUFS, the film at %.0f", loudness, FILM_LOUDNESS)
    return FILM_LOUDNESS - loudness
