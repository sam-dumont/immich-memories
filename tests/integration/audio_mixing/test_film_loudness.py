"""Every finished film is equally loud: with one song, with stems, and without any music."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.film_sound_encode import FILM_LOUDNESS, put_sound_on_film
from immich_memories.audio.mixer import DuckingConfig, MixConfig, mix_audio_with_ducking
from immich_memories.audio.mixer_helpers import mix_audio_with_4stem_ducking
from immich_memories.audio.music_generator_models import MusicStems
from immich_memories.generate_music import apply_music_file, level_film_sound
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.streaming_audio import extract_and_mix_audio
from tests.integration.features.film_probe import film_loudness

pytestmark = pytest.mark.integration

RATE = 48000
SECONDS = 12
_COLOURS = ("-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709")


def _tones(*levels: float, pitch: int = 440) -> np.ndarray:
    """One tone at these peak levels in decibels, one after the other."""
    each = RATE * SECONDS // len(levels)
    tone = np.sin(2 * np.pi * pitch * np.arange(each * len(levels)) / RATE)
    return tone * np.repeat([10 ** (level / 20) for level in levels], each)


def _write(path: Path, sound: np.ndarray) -> Path:
    raw = np.repeat(sound[:, None], 2, axis=1).astype("<f4").tobytes()
    command = ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "2"]
    subprocess.run([*command, "-i", "-", "-c:a", "pcm_f32le", str(path)], input=raw, check=True)
    return path


def _film(path: Path, sound: np.ndarray, *codec: str) -> Path:
    heard = _write(path.with_suffix(".wav"), sound)
    picture = f"color=black:s=32x32:r=30:d={SECONDS}"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", picture, "-i", str(heard)]
    codecs = [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        *_COLOURS,
        "-c:a",
        *(codec or ("pcm_f32le",)),
    ]
    subprocess.run([*command, *codecs, "-t", str(SECONDS), str(path)], check=True)
    return path


def _levels(path: Path, parts: int, pitch: int | None = None) -> list[float]:
    """How loud each of so many equal parts of a film is, or one pitch in it, away from its ends."""
    raw = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-"]
    sound = np.frombuffer(subprocess.run(raw, capture_output=True, check=True).stdout, "<f4")
    each = RATE * SECONDS // parts
    inside = (sound[n * each + RATE // 2 : (n + 1) * each - RATE // 2] for n in range(parts))
    if pitch is None:
        return [20 * np.log10(np.sqrt(np.mean(part**2)) + 1e-9) for part in inside]
    wave = np.exp(-2j * np.pi * pitch * np.arange(each - RATE) / RATE)
    return [20 * np.log10(abs(np.mean(part * wave)) + 1e-9) for part in inside]


def _config() -> MixConfig:
    ducking = DuckingConfig(music_volume_db=0.0, usual_volume_db=0.0)
    return MixConfig(ducking=ducking, fade_in_seconds=0, fade_out_seconds=0)


def _one_song(work: Path, song: Path) -> Path:
    film, output = _film(work / "film.mov", _tones(-200)), work / "out.mp4"
    mix_audio_with_ducking(film, song, output, _config())
    return output


def _four_stems(work: Path, song: Path) -> Path:
    film, output = _film(work / "film.mov", _tones(-200)), work / "out.mp4"
    still = _write(work / "still.wav", _tones(-200))
    mix_audio_with_4stem_ducking(film, song, still, still, still, output, _config())
    return output


def _no_music(work: Path, sound: Path) -> Path:
    film = work / "film.mp4"
    copied = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(sound), "-f", "f32le", "-ac", "1", "-"],
        capture_output=True,
        check=True,
    ).stdout
    _film(film, np.frombuffer(copied, "<f4"), "aac")
    level_film_sound(film, standalone_assembly_encoding_plan())
    return film


@pytest.mark.parametrize("level", [-30, -3], ids=["quiet", "loud"])
@pytest.mark.parametrize("make", [_one_song, _four_stems, _no_music])
def test_every_film_is_equally_loud(tmp_path: Path, make, level: float) -> None:
    film = make(tmp_path, _write(tmp_path / "song.wav", _tones(level)))

    assert film_loudness(film) == pytest.approx(FILM_LOUDNESS, abs=0.3)


def test_quiet_and_loud_passages_keep_their_distance(tmp_path: Path) -> None:
    film, output = _film(tmp_path / "film.mov", _tones(-20, -35, -26)), tmp_path / "out.mp4"

    put_sound_on_film(film, "[0:a]anull", output, SECONDS)

    first, second, third = _levels(output, 3)
    assert first - second == pytest.approx(15, abs=0.2)
    assert first - third == pytest.approx(6, abs=0.2)


def test_silence_between_two_sounds_does_not_make_them_louder(tmp_path: Path) -> None:
    film, output = _film(tmp_path / "film.mov", _tones(-20, -200, -200, -200)), tmp_path / "out.mp4"

    put_sound_on_film(film, "[0:a]anull", output, SECONDS)

    assert film_loudness(output) == pytest.approx(FILM_LOUDNESS, abs=0.4)


@pytest.mark.parametrize("level", [-200, -75], ids=["digital-silence", "hiss"])
def test_a_film_that_is_only_silence_stays_silent(tmp_path: Path, level: float) -> None:
    film, output = _film(tmp_path / "film.mov", _tones(level)), tmp_path / "out.mp4"

    put_sound_on_film(film, "[0:a]anull", output, SECONDS)

    [heard] = _levels(output, 1)
    assert heard < level + 1 or heard < -100


def _with_song(work: Path, volume: float, *levels: float, stems: bool = False) -> Path:
    """A film whose own sound has these levels, with a song at this ``--music-volume``."""
    song = _write(work / "song.wav", _tones(-12, pitch=1000))
    still = _write(work / "still.wav", _tones(-200))
    film = _film(work / "film.mp4", _tones(*levels), "aac")
    apply_music_file(
        film,
        song,
        volume,
        standalone_assembly_encoding_plan(),
        stems=MusicStems(vocals=still, drums=song, bass=still, other=still) if stems else None,
    )
    return film


@pytest.mark.parametrize("stems", [False, True], ids=["song", "stems"])
@pytest.mark.parametrize(("volume", "quieter"), [(1.0, 0), (0.5, 10), (0.0, 20)])
def test_a_music_volume_somebody_set_changes_a_film_with_only_the_song(
    tmp_path: Path, volume: float, quieter: float, stems: bool
) -> None:
    film = _with_song(tmp_path, volume, -200, stems=stems)

    assert film_loudness(film) == pytest.approx(FILM_LOUDNESS - quieter, abs=0.4)


@pytest.mark.parametrize("stems", [False, True], ids=["song", "stems"])
def test_a_music_volume_somebody_set_leaves_the_videos_as_loud_as_they_were(
    tmp_path: Path, stems: bool
) -> None:
    video, song = {}, {}
    for volume in (1.0, 0.5, 0.0):
        work = tmp_path / str(volume)
        work.mkdir()
        # The first half is a video with sound, the second a photo.
        film = _with_song(work, volume, -20, -200, stems=stems)
        video[volume], _ = _levels(film, 2, pitch=440)
        _, song[volume] = _levels(film, 2, pitch=1000)

    for volume, quieter in ((0.5, 10), (0.0, 20)):
        assert video[volume] == pytest.approx(video[1.0], abs=0.2)
        assert song[1.0] - song[volume] == pytest.approx(quieter, abs=0.4)


def _neighbouring_levels(work: Path, first: np.ndarray, second: np.ndarray) -> list[float]:
    takes = [_write(work / "first.wav", first), _write(work / "second.wav", second)]
    clips = [AssemblyClip(take, 2.0) for take in takes * (SECONDS // 4)]
    sound = work / "clips.m4a"
    extract_and_mix_audio(clips, ["cut"] * (len(clips) - 1), sound)
    return _levels(sound, len(clips))


def _speech(level: float) -> np.ndarray:
    speech = np.load(Path(__file__).parents[2] / "fixtures/speech/synthetic_speech_16k.npy")
    return np.repeat(speech[: 2 * 16000] / 32768, RATE // 16000) * level


def test_one_click_does_not_turn_down_the_whole_conversation(tmp_path: Path) -> None:
    quiet = _speech(0.1)
    clicked = quiet.copy()
    clicked[RATE // 4] = 0.9

    # The middle second contains the same words in each take, after the click.
    levels = _neighbouring_levels(tmp_path, quiet, clicked)
    assert max(levels) - min(levels) < 2, levels


@pytest.mark.parametrize("level", [0.05, 0.02])
def test_a_bang_leaves_the_words_as_loud_as_in_the_next_clip(tmp_path: Path, level: float) -> None:
    quiet = _speech(level)
    # A 50 ms burst at 250 ms, clear of the second we measure.
    start, length = RATE // 4, RATE // 20
    quiet[start : start + length] = np.random.default_rng(42).uniform(-0.3, 0.3, length)

    levels = _neighbouring_levels(tmp_path, quiet, _speech(0.8))
    assert max(levels) - min(levels) < 2, levels


def test_a_one_second_laugh_keeps_its_level(tmp_path: Path) -> None:
    quiet = _speech(0.05)
    laugh = quiet.copy()
    # Repeat the fixture's first "ah" four times. Its ordinary speech pauses mid-clip.
    laugh[RATE // 2 : 3 * RATE // 2] = np.tile(_speech(0.8)[: RATE // 4], 4)

    # With the whole clip setting the gain, the laugh measured -13.22 dB.
    levels = _neighbouring_levels(tmp_path, laugh, quiet)
    for level in levels[::2]:
        assert level == pytest.approx(-13.22, abs=1)


def test_equal_clips_without_a_bang_keep_their_level(tmp_path: Path) -> None:
    quiet = _speech(0.05)
    # The same words measured -16.75 dB before discounting short hits.
    for level in _neighbouring_levels(tmp_path, quiet, quiet):
        assert level == pytest.approx(-16.75, abs=2.5)


@pytest.mark.parametrize("peak", [0.001, 0.01])
def test_one_faint_tap_does_not_bring_up_the_hiss(tmp_path: Path, peak: float) -> None:
    hiss = np.random.default_rng(42).standard_normal(2 * RATE) * 0.00003
    tap = hiss.copy()
    # Measure the hiss after the tap, leaving the tap itself outside the middle second.
    start, ms = RATE // 4, RATE // 1000
    tap[start : start + ms] = peak * np.sin(2 * np.pi * 440 * np.arange(ms) / RATE)

    assert max(_neighbouring_levels(tmp_path, hiss, tap)) < -70
