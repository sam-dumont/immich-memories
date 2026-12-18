"""Real-FFmpeg check that a J or L cut moves the sound off the picture's join, and only the sound (#2474).

Each source plays one tone before its window and another inside it, so the film's
sound says exactly whose sound plays when, and whether the sound heard before a
picture came from the source before the window.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.margin_sound import extract_margin_sound, margin_start
from immich_memories.processing.split_edits import SPLIT_BLEND
from immich_memories.processing.streaming_audio import extract_and_mix_audio
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

FPS = 30
RATE = 48_000
# The issue's bar: the sound changes hands within one AAC frame of where the split puts it.
AAC_FRAME = 1024 / RATE
# Window starts and lengths in each 12 s source.
START, LENGTH = 5.0, 4.0


def _source(
    path: Path, before_hz: int, inside_hz: int, after_hz: int, start: float = START
) -> Path:
    # A little noise under the tones, as under any real sound: a pure tone repeats every
    # cycle, and the margin sound is found by matching what the picture plays.
    tone = (
        f"if(lt(t,{start}),sin(2*PI*{before_hz}*t),"
        f"if(lt(t,{start + LENGTH}),sin(2*PI*{inside_hz}*t),sin(2*PI*{after_hz}*t)))*0.3"
        "+0.6*(2*random(0)-1)"
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc='{tone}':s={RATE}:d=12",
         "-ac", "2", "-c:a", "pcm_f32le", str(path)],
        check=True,
    )  # fmt: skip
    return path


def _window(source: Path, out: Path) -> Path:
    """The sound the picture plays: exactly the window, as the decode pass hands it over."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", str(START), "-i", str(source), "-t", str(LENGTH),
         "-c:a", "pcm_f32le", str(out)],
        check=True,
    )  # fmt: skip
    return out


def _clip(tmp: Path, name: str, hz: tuple[int, int, int], speech) -> tuple[AssemblyClip, Path]:
    source = _source(tmp / f"{name}-source.wav", *hz)
    played = _window(source, tmp / f"{name}-played.wav")
    segment = tmp / f"{name}.mp4"
    margins = extract_margin_sound(source, START, START + LENGTH, segment)
    assert margins is not None
    zero = margin_start(START)
    clip = AssemblyClip(
        segment,
        LENGTH,
        speech=tuple((START + a - zero, START + b - zero) for a, b in speech),
        sound_margins=margins,
    )
    return clip, played


def _samples(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, dtype=np.float32)


def _tone_at(samples: np.ndarray, second: float, hz: int) -> float:
    """How much of one tone plays in the 20 ms around `second`."""
    start = int(second * RATE)
    chunk = samples[start - 480 : start + 480].astype(np.float64)
    t = np.arange(len(chunk)) / RATE
    return float(np.hypot(chunk @ np.sin(2 * np.pi * hz * t), chunk @ np.cos(2 * np.pi * hz * t)))


def _handover(samples: np.ndarray, out_hz: int, in_hz: int, around: float) -> float:
    """The second where the incoming tone gets as loud as the outgoing one, to the sample."""
    lo, hi = int((around - 0.25) * RATE), int((around + 0.25) * RATE)
    step = 48
    seconds = np.arange(lo, hi, step) / RATE
    louder = [_tone_at(samples, s, in_hz) >= _tone_at(samples, s, out_hz) for s in seconds]
    return float(seconds[louder.index(True)])


def _mix(
    tmp: Path,
    clips: list[AssemblyClip],
    played: list[Path],
    transitions: list[str],
    *,
    normalize: bool = False,
):
    out = tmp / "mix.m4a"
    extract_and_mix_audio(
        clips, transitions, out, fps=FPS, normalize_audio=normalize, pre_extracted_audio=played
    )
    return _samples(out)


# A film's sound is loudness-normalised by default; the split must survive it.
loudness = pytest.mark.parametrize("normalize", [False, True], ids=["as-recorded", "normalised"])


@loudness
def test_a_j_cut_starts_the_next_videos_sound_early_from_before_its_window(
    tmp_path: Path, normalize: bool
) -> None:
    outgoing, out_played = _clip(tmp_path, "a", (300, 440, 500), speech=())
    # The incoming video's sentence starts 0.4 s before its window.
    incoming, in_played = _clip(tmp_path, "b", (660, 880, 990), speech=[(-0.4, 2.0)])

    samples = _mix(
        tmp_path, [outgoing, incoming], [out_played, in_played], ["cut"], normalize=normalize
    )

    assert len(samples) == 2 * LENGTH * RATE  # the picture's length, to the sample
    handover = _handover(samples, 440, 660, LENGTH - 0.5)
    # The sound changes hands 0.5 s before the picture does.
    assert handover == pytest.approx(LENGTH - 0.5, abs=AAC_FRAME)
    # What leads is the incoming source's own sound from before its window...
    assert _tone_at(samples, LENGTH - 0.2, 660) > 3 * _tone_at(samples, LENGTH - 0.2, 440)
    # ...and once its picture is on, its window's sound, in sync.
    assert _tone_at(samples, LENGTH + 0.2, 880) > 3 * _tone_at(samples, LENGTH + 0.2, 660)


@loudness
def test_an_l_cut_carries_the_outgoing_sound_past_its_last_frame(
    tmp_path: Path, normalize: bool
) -> None:
    # The outgoing video's last word runs 0.25 s past its window.
    outgoing, out_played = _clip(tmp_path, "a", (300, 440, 500), speech=[(2.5, LENGTH + 0.25)])
    incoming, in_played = _clip(tmp_path, "b", (660, 880, 990), speech=[(1.5, 3.0)])

    samples = _mix(
        tmp_path, [outgoing, incoming], [out_played, in_played], ["cut"], normalize=normalize
    )

    assert len(samples) == 2 * LENGTH * RATE
    handover = _handover(samples, 500, 880, LENGTH + 0.35)
    assert handover == pytest.approx(LENGTH + 0.35, abs=AAC_FRAME)
    # The whole last word plays before the blend into the next sound begins.
    assert handover - SPLIT_BLEND / 2 >= LENGTH + 0.25 - AAC_FRAME
    assert _tone_at(samples, LENGTH + 0.2, 500) > 3 * _tone_at(samples, LENGTH + 0.2, 880)


def test_an_l_cut_from_a_cut_opening_on_encoder_priming_stays_in_sync(tmp_path: Path) -> None:
    """A cut from a video's first frame opens on its encoder's priming, which its margins skip."""
    priming = 2112  # an AAC encoder's, in samples: 44 ms
    source = _source(tmp_path / "a-source.wav", 300, 440, 500, start=0.0)
    played = tmp_path / "a-played.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-af",
         f"adelay=delays={priming}S:all=1,atrim=end_sample={int(LENGTH * RATE)}",
         "-c:a", "pcm_f32le", str(played)],
        check=True,
    )  # fmt: skip
    margins = extract_margin_sound(source, 0.0, LENGTH, tmp_path / "a.mp4")
    assert margins is not None
    # Its last word runs 0.25 s past the window, on the source's clock.
    outgoing = AssemblyClip(
        tmp_path / "a.mp4", LENGTH, speech=((2.5, LENGTH + 0.25),), sound_margins=margins
    )
    incoming, in_played = _clip(tmp_path, "b", (660, 880, 990), speech=[(1.5, 3.0)])

    samples = _mix(tmp_path, [outgoing, incoming], [played, in_played], ["cut"])

    assert len(samples) == 2 * LENGTH * RATE
    # The source's window ends 44 ms into the L, as the picture plays it: in sync.
    change = _handover(samples, 440, 500, LENGTH)
    assert change == pytest.approx(LENGTH + priming / RATE, abs=AAC_FRAME / 2)


def test_a_join_onto_a_photo_keeps_its_sound_with_its_picture(tmp_path: Path) -> None:
    video, played = _clip(tmp_path, "a", (300, 440, 500), speech=[(2.5, LENGTH + 0.25)])
    photo = AssemblyClip(tmp_path / "photo.mp4", LENGTH, is_photo=True)
    silence = tmp_path / "photo.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo",
         "-t", str(LENGTH), "-c:a", "pcm_f32le", str(silence)],
        check=True,
    )  # fmt: skip

    samples = _mix(tmp_path, [video, photo], [played, silence], ["cut"])

    assert len(samples) == 2 * LENGTH * RATE
    assert _tone_at(samples, LENGTH - 0.05, 440) > 3 * _tone_at(samples, LENGTH - 0.05, 500)
    assert _tone_at(samples, LENGTH + 0.05, 500) < 1e-3


def test_a_sound_that_repeats_cannot_be_placed_and_keeps_its_sound_with_its_picture(
    tmp_path: Path,
) -> None:
    """A steady hum matches itself a cycle away: no split may guess where its picture is."""
    from immich_memories.processing.margin_sound import locate_picture_sound

    hum = tmp_path / "hum.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f=100:r={RATE}:d=12",
         "-ac", "2", "-c:a", "pcm_f32le", str(hum)],
        check=True,
    )  # fmt: skip
    margins = extract_margin_sound(hum, START, START + LENGTH, tmp_path / "hum.mp4")
    assert margins is not None
    assert (
        locate_picture_sound(margins, ["-i", str(_window(hum, tmp_path / "p.wav"))], LENGTH) is None
    )


def test_normalised_clips_keep_their_sound_under_their_own_picture(tmp_path: Path) -> None:
    """Loudness normalisation hands back up to 100 ms short; each clip is padded back, not shifted."""
    clips, played = [], []
    # 121 frames: 4.033 s, a length loudnorm shortens.
    length = 121 / FPS
    for index, hz in enumerate((440, 660, 880, 1100, 1320, 1540)):
        sound = tmp_path / f"{index}.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             f"aevalsrc='sin(2*PI*{hz}*t)*0.3+0.2*(2*random(0)-1)':s={RATE}:d={length}",
             "-ac", "2", "-c:a", "pcm_f32le", str(sound)],
            check=True,
        )  # fmt: skip
        clips.append(AssemblyClip(tmp_path / f"{index}.mp4", length))
        played.append(sound)

    samples = _mix(tmp_path, clips, played, ["cut"] * 5, normalize=True)

    # To the sample, but for the last AAC frame (1024 samples) that FFmpeg 7 decodes with
    # its padding when the film's length isn't a whole number of frames.
    expected = round(6 * length * RATE)
    assert expected <= len(samples) < expected + 1024
    # The last clip's tone still starts with its picture, not a sixth of a second early.
    last = 5 * length
    assert _tone_at(samples, last + 0.05, 1540) > 3 * _tone_at(samples, last + 0.05, 1320)
    assert _tone_at(samples, last - 0.05, 1320) > 3 * _tone_at(samples, last - 0.05, 1540)
