"""Cut the recordings of a performance and join them into the film's one soundtrack.

`recorded_soundtrack` says what plays when. Here each piece is brought to one loudness, two
pieces cross for a moment where they meet, and the last one fades with the film's ending.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np

from immich_memories.audio.audio_decode import audio_timeout, decode_mono_float
from immich_memories.audio.film_sound_encode import FILM_LOUDNESS, RECORDING_FLOOR
from immich_memories.audio.recorded_soundtrack import CROSS_SECONDS, Piece
from immich_memories.processing.clip_probing import probe_format_duration

logger = logging.getLogger(__name__)

_OPENS_SECONDS = 0.8
# How far from its cut a change of recording may be heard, to fall in a pause of the music.
_NEAR_CUT_SECONDS = 0.5
_STEP_SECONDS = 0.05
_DB_PER_SECOND_AWAY = 4.0
# Where nothing is left to cross with, just enough to keep the cut from clicking.
_CLICK_SECONDS = 0.02
# A phone moves, or a singer steps back: over some seconds a recording is evened out, by 6 dB
# at most, so a quiet passage stays quieter.
_LEVELLED = "dynaudnorm=framelen=500:gausssize=9:maxgain=2:targetrms=0.16:peak=0.9:altboundary=1"
_RATE = 8000
# A film's sound that matches its recording this well is that recording.
_SAME_SOUND = 0.5


def between_phrases(
    pieces: Sequence[Piece], files: Mapping[str, Path], lengths: Mapping[str, float]
) -> list[Piece]:
    """The pieces, each change of recording moved to the quietest instant close to its cut.

    A singer breathes or a drum rests somewhere in half a second: the change falls there and
    not in the middle of a note. Both recordings keep their place in the film, so a video stays
    in step with its sound.
    """
    levels = {name: _levels(path) for name, path in files.items()}
    moved = list(pieces)
    for at in range(1, len(pieces)):
        before, after = moved[at - 1], moved[at]
        ends = before.source + before.seconds
        earliest = -min(_NEAR_CUT_SECONDS, after.source, before.seconds / 2)
        latest = min(_NEAR_CUT_SECONDS, lengths[before.recording] - ends - CROSS_SECONDS)
        steps = np.arange(earliest, max(latest, 0.0) + 1e-6, _STEP_SECONDS)
        heard = [
            _level_at(levels[before.recording], ends + step)
            + _level_at(levels[after.recording], after.source + step)
            # The nearer of two equally quiet instants.
            + abs(step) * _DB_PER_SECOND_AWAY
            for step in steps
        ]
        shift = float(steps[int(np.argmin(heard))])
        moved[at - 1] = replace(before, seconds=before.seconds + shift)
        moved[at] = replace(after, source=after.source + shift, seconds=after.seconds - shift)
    return moved


def _levels(path: Path) -> np.ndarray:
    """How loud a recording is, in dB, every ``_STEP_SECONDS``."""
    samples = decode_mono_float(path, _RATE)
    block = round(_STEP_SECONDS * _RATE)
    if samples is None or samples.size < block:
        return np.zeros(1)
    blocks = samples[: samples.size // block * block].reshape(-1, block)
    return 10 * np.log10(np.mean(blocks.astype(np.float64) ** 2, axis=1) + 1e-9)


def _level_at(levels: np.ndarray, second: float) -> float:
    """The level over the crossing that starts there."""
    first = min(max(0, round(second / _STEP_SECONDS)), levels.size - 1)
    return float(np.mean(levels[first : first + round(CROSS_SECONDS / _STEP_SECONDS)]))


def mix_recordings(
    pieces: Sequence[Piece], files: Mapping[str, Path], output: Path, ending_seconds: float
) -> Path:
    """The whole soundtrack as one file, as long as the pieces together."""
    seconds = sum(piece.seconds for piece in pieces)
    lengths = {name: probe_format_duration(path) for name, path in files.items()}
    pieces = between_phrases(pieces, files, lengths)
    inputs, chains, at, crossing = [], [], 0.0, _OPENS_SECONDS
    for index, piece in enumerate(pieces):
        path = files[piece.recording]
        # What is left of it after its piece fades under the next one's start.
        left = lengths[piece.recording] - piece.source - piece.seconds
        opens, crossing = crossing, max(_CLICK_SECONDS, min(CROSS_SECONDS, left))
        fades = piece.seconds + min(left, 0.0) - (0 if left >= _CLICK_SECONDS else _CLICK_SECONDS)
        inputs += ["-ss", f"{piece.source:.3f}", "-t", f"{piece.seconds + crossing:.3f}"]
        inputs += ["-i", str(path)]
        gain = FILM_LOUDNESS - loudness(path, piece.source, piece.seconds)
        chains.append(
            f"[{index}:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.2f}dB,"
            f"{_LEVELLED},afade=t=in:d={opens:.3f}:curve=qsin,"
            f"afade=t=out:st={fades:.3f}:d={crossing:.3f}:curve=qsin,"
            f"adelay={round(at * 1000)}:all=1[p{index}]"
        )
        at += piece.seconds
    fade = min(max(ending_seconds, _OPENS_SECONDS), seconds)
    joined = "".join(f"[p{index}]" for index in range(len(pieces)))
    chains.append(
        f"{joined}amix=inputs={len(pieces)}:duration=longest:normalize=0,"
        # Once a piece has ended, amix sends the rest on without times: a fade never starts.
        f"asetpts=N/SR/TB,"
        f"afade=t=out:st={seconds - fade:.3f}:d={fade:.3f},"
        f"apad=whole_dur={seconds:.3f},atrim=0:{seconds:.3f}[film]"
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chains)]
        + ["-map", "[film]", "-c:a", "pcm_f32le", str(output)],
        capture_output=True,
        check=True,
        timeout=audio_timeout(seconds),
    )
    return output


def loudness(path: Path, start: float, seconds: float) -> float:
    """How loud these seconds are, in LUFS; the film's own loudness where nothing is heard."""
    heard = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}"]
        + ["-i", str(path), "-map", "0:a:0", "-af", "ebur128", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=audio_timeout(seconds),
    ).stderr
    levels = re.findall(r"I:\s+(-?[\d.]+) LUFS", heard)
    level = float(levels[-1]) if levels else FILM_LOUDNESS
    return level if level > RECORDING_FLOOR else FILM_LOUDNESS


def heard_from(recording: Path, film: Path, start: float, seconds: float) -> float | None:
    """The second of ``recording`` that the film plays at ``start``, found by its sound.

    A title can play a clip's opening before the clip itself, and an encoder starts on its own
    frame: the film's sound tells where the picture is. None when it is not that recording.
    """
    whole, played = decode_mono_float(recording, _RATE), decode_mono_float(film, _RATE)
    if whole is None or played is None:
        return None
    # The clip's edges are faded, or shared with the shot beside it.
    edge = min(0.5, seconds / 4)
    part = played[round((start + edge) * _RATE) : round((start + seconds - edge) * _RATE)]
    if part.size < _RATE // 2 or part.size > whole.size or not part.any():
        return None
    size = whole.size + part.size
    spectrum = np.fft.rfft(whole, size) * np.conj(np.fft.rfft(part, size))
    match = np.fft.irfft(spectrum, size)[: whole.size - part.size + 1]
    energy = np.concatenate(([0.0], np.cumsum(whole.astype(np.float64) ** 2)))
    around = energy[part.size :] - energy[: whole.size - part.size + 1]
    alike = match / np.sqrt(np.maximum(around, 1e-9) * float(np.sum(part.astype(np.float64) ** 2)))
    best = int(np.argmax(alike))
    if alike[best] < _SAME_SOUND:
        return None
    return max(0.0, best / _RATE - edge)
