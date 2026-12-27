"""Real-FFmpeg check that a long film plays one library track, looped on its own bar lines.

A film longer than its bundled track, or a track from your music folder, plays that one
track for its whole length: no second track joins it. The loop meets itself on a bar
line in a short crossfade, so the bar grid runs straight on, the level never dips at a
seam, no splice clicks, and the music still fades out at the film's end.
"""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.mixer import DuckingConfig, MixConfig, mix_audio_with_ducking
from immich_memories.audio.music_generator_models import MUSIC_TAIL_SECONDS
from immich_memories.config.loader import Config
from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.generate_music import resolve_music

# WHY: FFmpeg only, no ML model, so it is not pinned to the heavy audio_ml xdist group.
pytestmark = pytest.mark.integration

RATE = 48000
BPM = 120
BEAT = 60 / BPM
BAR = 4 * BEAT
TONE_A, TONE_B = 440.0, 311.0
TRACK_SECONDS = 12.0
FILM_SECONDS = 3 * TRACK_SECONDS
FADE_SECONDS = 2.0


def _write_take(path: Path, *, hz: float, phase: float, level: float, seconds: float) -> None:
    count = int(RATE * seconds)
    t = np.arange(count) / RATE
    signal = 0.3 * level * np.sin(2 * np.pi * hz * t)
    noise = np.random.default_rng(0).uniform(-1, 1, int(0.004 * RATE))
    beat = 0
    while (start := phase + beat * BEAT) < seconds - 0.01:
        at = int(start * RATE)
        accent = 1.0 if beat % 4 == 0 else 0.35
        end = min(at + noise.size, count)
        signal[at:end] += level * accent * noise[: end - at]
        beat += 1
    stereo = np.repeat(np.clip(signal, -1, 1)[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes((stereo * 32767).astype("<i2").tobytes())


def _mono(path: Path) -> np.ndarray:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _tone_levels(samples: np.ndarray, hz: float) -> np.ndarray:
    """Per-20 ms frame magnitude of one sustained tone (clicks are broadband and short)."""
    frame = int(0.1 * RATE)
    hop = int(0.02 * RATE)
    window = np.hanning(frame)
    bin_index = round(hz * frame / RATE)
    levels = []
    for start in range(0, samples.size - frame, hop):
        spectrum = np.abs(np.fft.rfft(samples[start : start + frame] * window))
        levels.append(spectrum[bin_index - 1 : bin_index + 2].max())
    return np.asarray(levels)


def _accent_times(samples: np.ndarray) -> np.ndarray:
    """Onsets of the loud bar-accent clicks."""
    edge = np.abs(np.diff(samples))
    hop = int(0.005 * RATE)
    envelope = np.array([edge[i : i + hop].max() for i in range(0, edge.size - hop, hop)])
    loud = envelope > 0.6 * envelope.max()
    onsets = np.flatnonzero(loud[1:] & ~loud[:-1]) + 1
    times = onsets * hop / RATE
    keep = [times[0]] if times.size else []
    for value in times[1:]:
        if value - keep[-1] > 0.2:
            keep.append(value)
    return np.asarray(keep)


def _library(root: Path) -> Path:
    """Two calm tracks at the same tempo over different tones, laid out like the bundle."""
    folder = root / "calm"
    folder.mkdir(parents=True)
    _write_take(folder / "a.wav", hz=TONE_A, phase=0.13, level=0.4, seconds=TRACK_SECONDS)
    _write_take(folder / "b.wav", hz=TONE_B, phase=0.31, level=0.4, seconds=TRACK_SECONDS)
    return root


def _empty(folder: Path) -> Path:
    folder.mkdir(parents=True)
    return folder


def _config(own_folder: Path | None) -> Config:
    config = Config()
    config.ace_step.enabled = config.musicgen.enabled = False
    if own_folder is not None:
        config.audio.local_music_dir = str(own_folder)
    return config


@pytest.fixture(params=["bundled", "own folder"])
def film_track(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    library = _library(tmp_path / "library")
    own = request.param == "own folder"
    selection = resolve_music(
        _config(library if own else None),
        None,
        no_music=False,
        assembly_clips=[],
        run_output_dir=tmp_path / "run",
        memory_type=None,
        # An empty bundle, so the own-folder film can only play your track.
        bundled_library=_empty(tmp_path / "bundle") if own else library,
        transition_overlap=0.0,
        video_duration=FILM_SECONDS,
    )
    assert selection.path is not None
    return selection.path


@pytest.fixture
def film_music(film_track: Path) -> np.ndarray:
    return _mono(film_track)


def _body(samples: np.ndarray) -> np.ndarray:
    """The film's music before its closing fade."""
    return samples[: int((FILM_SECONDS - FADE_SECONDS - 0.5) * RATE)]


def test_the_music_lasts_the_whole_film(film_music: np.ndarray) -> None:
    # And past it: the loop's own closing fade falls after the film, whose mix fades it once.
    assert film_music.size / RATE == pytest.approx(FILM_SECONDS + MUSIC_TAIL_SECONDS, abs=0.1)


def test_one_track_plays_the_whole_film(film_music: np.ndarray) -> None:
    body = _body(film_music)
    a, b = _tone_levels(body, TONE_A), _tone_levels(body, TONE_B)
    chosen, other = (a, b) if a.mean() > b.mean() else (b, a)

    assert other.max() < 0.05 * chosen.max(), "a second track joined the loop"


def test_the_bar_grid_runs_on_across_every_loop(film_music: np.ndarray) -> None:
    gaps = np.diff(_accent_times(_body(film_music)))

    assert gaps.size >= int(FILM_SECONDS / BAR) - 3
    assert np.all(np.abs(gaps - BAR) < 0.06), gaps


def test_the_loop_seams_neither_dip_nor_click(film_music: np.ndarray) -> None:
    body = _body(film_music)[int(0.2 * RATE) :]
    a, b = _tone_levels(body, TONE_A), _tone_levels(body, TONE_B)
    tone = a if a.mean() > b.mean() else b
    median = np.median(tone)

    # A gap or an out-of-phase splice shows as the sustained tone dropping away.
    assert tone.min() > 0.5 * median
    # A splice click is one sample step far larger than the sustained tone ever takes;
    # the bar accents are broadband by design, so they are left out.
    steps = np.abs(np.diff(body))
    between_beats = np.ones(steps.size, dtype=bool)
    for downbeat in _accent_times(body):
        for at in downbeat + BEAT * np.arange(-4, 4):
            between_beats[max(int((at - 0.01) * RATE), 0) : int((at + 0.02) * RATE)] = False
    tone_steps = steps[between_beats]
    assert tone_steps.max() < 1.5 * np.percentile(tone_steps, 99.9)


def test_the_music_fades_out_with_the_films_ending(film_track: Path, tmp_path: Path) -> None:
    """One even fade over the ending: heard until the last frames, gone with them."""
    silent = tmp_path / "silent.mp4"
    subprocess.run(  # noqa: S603, S607
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=black:s=64x64:r=10:d={FILM_SECONDS}",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={FILM_SECONDS}",
            "-c:v", "libx264", "-c:a", "aac", "-shortest", str(silent),
        ],
        check=True,
    )  # fmt: skip
    mix = MixConfig(ducking=DuckingConfig(), normalize_audio=False, ending_seconds=ENDING_SECONDS)
    film = _mono(mix_audio_with_ducking(silent, film_track, tmp_path / "film.mp4", mix))

    def rms(start: float, end: float) -> float:
        part = film[int(start * RATE) : int(end * RATE)]
        return float(np.sqrt(np.mean(np.square(part))))

    body = rms(FILM_SECONDS - 7.0, FILM_SECONDS - ENDING_SECONDS)
    assert rms(FILM_SECONDS - 0.1, FILM_SECONDS) < 0.1 * body
    middle = FILM_SECONDS - ENDING_SECONDS / 2
    assert 0.35 * body < rms(middle - 0.3, middle + 0.3) < 0.65 * body


@pytest.mark.parametrize("film_track", ["bundled"], indirect=True)
def test_what_the_app_remembers_about_a_track_stays_in_the_sealed_home(
    film_track: Path, sealed_home: Path
) -> None:
    kept = sealed_home / ".immich-memories" / "cache" / "file-facts" / "track-plays.json"

    assert film_track.is_file()
    assert "a.wav" in kept.read_text(encoding="utf-8")
