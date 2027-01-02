"""Real samples prove that stems leave room for speech and existing music."""

from __future__ import annotations

import subprocess
import wave

import numpy as np
import pytest

from immich_memories.audio.mixer import DuckingConfig, MixConfig, mix_audio_with_ducking
from immich_memories.audio.mixer_helpers import (
    mix_audio_with_4stem_ducking,
    mix_audio_with_stem_ducking,
)

pytestmark = pytest.mark.integration
RATE = 44100


def _write_audio(path, samples):
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes((samples * 32767).astype("<i2").tobytes())


def _film(folder, samples):
    """A black film with this sound."""
    sound, video = folder / "sound.wav", folder / "video.mp4"
    _write_audio(sound, samples)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi"]
        + ["-i", f"color=black:s=32x32:r=10:d={len(samples) / RATE}"]
        + ["-i", str(sound), "-c:v", "libx264", "-c:a", "aac", str(video)],
        check=True,
    )
    return video


def _amplitude(samples, frequency, start, end):
    section = samples[int(start * RATE) : int(end * RATE)]
    time = np.arange(len(section)) / RATE
    return abs(np.mean(section * np.exp(-2j * np.pi * frequency * time))) * 2


@pytest.mark.parametrize("use_stems", [False, True], ids=["song", "stems"])
def test_the_song_drops_six_db_for_a_loud_second_then_returns(tmp_path, use_stems):
    time = np.arange(6 * RATE) / RATE
    burst = (time >= 2) & (time < 3)
    video = _film(tmp_path, np.where(burst, 0.15, 0.01) * np.sin(2 * np.pi * 1500 * time))
    song, silence, mixed = (tmp_path / name for name in ("song.wav", "silence.wav", "mixed.mp4"))
    _write_audio(song, 0.05 * np.sin(2 * np.pi * 440 * time))
    _write_audio(silence, np.zeros_like(time))
    config = MixConfig(
        ducking=DuckingConfig(threshold=1),  # isolate the extra drop from the compressor
        normalize_audio=False,
        fade_in_seconds=0,
        fade_out_seconds=0,
    )
    # Two clips overlap in the fade. Their drops must not add up.
    config.lift_windows = [(2.0, 2.7), (2.5, 3.0)]
    if use_stems:
        mix_audio_with_4stem_ducking(video, silence, silence, silence, song, mixed, config=config)
    else:
        mix_audio_with_ducking(video, song, mixed, config)
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mixed)]
        + ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    )
    samples = np.frombuffer(pcm, dtype=np.float32)
    before = _amplitude(samples, 440, 0.5, 1.5)

    def level(at):
        return 20 * np.log10(_amplitude(samples, 440, at - 0.05, at + 0.05) / before)

    assert level(2.6) == pytest.approx(-6, abs=0.4)
    assert level(1.85) == pytest.approx(-3, abs=0.5)
    assert level(3.3) == pytest.approx(-3, abs=0.5)
    assert level(4.0) == pytest.approx(0, abs=0.4)


def test_stems_duck_under_speech_and_all_respect_existing_music(tmp_path):
    time = np.arange(6 * RATE) / RATE
    voice = 0.3 * np.sin(2 * np.pi * 1500 * time) * ((time >= 1) & (time < 2))
    voice += 0.01 * np.sin(2 * np.pi * 1500 * time) * ((time >= 4) & (time < 5))  # soft music
    voice_path = tmp_path / "voice.wav"
    _write_audio(voice_path, voice)
    video = tmp_path / "video.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=32x32:r=10:d=6",
            "-i",
            str(voice_path),
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(video),
        ],
        check=True,
    )
    stems = []
    for frequency in (110, 220, 440, 880):
        path = tmp_path / f"stem-{frequency}.wav"
        _write_audio(path, 0.05 * np.sin(2 * np.pi * frequency * time))
        stems.append(path)
    output = mix_audio_with_4stem_ducking(
        video,
        *stems,
        tmp_path / "mixed.mp4",
        config=MixConfig(
            ducking=DuckingConfig(music_volume_db=-6, attack_ms=10, release_ms=100),
            normalize_audio=False,
            fade_in_seconds=0,
            fade_out_seconds=0,
            mute_windows=[(4, 5)],
        ),
    )
    audio = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(output),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-",
        ],
    )
    samples = np.frombuffer(audio, dtype=np.float32)
    assert len(samples) / RATE == pytest.approx(6, abs=0.05)
    assert _amplitude(samples, 1500, 1.3, 1.6) > 0.2
    for frequency in (110, 220, 440, 880):
        assert _amplitude(samples, frequency, 1.3, 1.6) < (
            _amplitude(samples, frequency, 3.3, 3.6) * 0.8
        )
    for frequency in (110, 220, 440, 880):
        assert _amplitude(samples, frequency, 4.3, 4.6) < (
            _amplitude(samples, frequency, 3.3, 3.6) * 0.1
        )


@pytest.mark.parametrize("use_stems", [True, False])
def test_the_music_comes_back_evenly_and_on_a_beat(tmp_path, use_stems):
    """A film whose clip from 2 to 4 s has music of its own; the song's beat is at 4.7 s."""
    time = np.arange(7 * RATE) / RATE
    video = _film(tmp_path, 0.01 * np.sin(2 * np.pi * 1500 * time) * ((time >= 2) & (time < 4)))
    song, silence, mixed = (tmp_path / name for name in ("song.wav", "silence.wav", "mixed.mp4"))
    _write_audio(song, 0.05 * np.sin(2 * np.pi * 440 * time))
    _write_audio(silence, np.zeros_like(time))
    config = MixConfig(
        ducking=DuckingConfig(music_volume_db=0, usual_volume_db=0),
        normalize_audio=False,
        fade_in_seconds=0,
        fade_out_seconds=0,
        mute_windows=[(2.0, 4.0)],
        music_beats=(3.5, 4.1, 4.7, 5.3),
    )
    if use_stems:
        mix_audio_with_4stem_ducking(video, silence, silence, silence, song, mixed, config=config)
    else:
        mix_audio_with_ducking(video, song, mixed, config)
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mixed)]
        + ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    )
    samples = np.frombuffer(pcm, dtype=np.float32)
    alone = _amplitude(samples, 440, 0.5, 1.5)
    levels = [
        20 * np.log10(_amplitude(samples, 440, at, at + 0.1) / alone)
        for at in np.arange(3.5, 5.45, 0.1)
    ]

    assert max(levels[:5]) < -24  # aside to the end of the clip
    assert levels[5:12] == pytest.approx(
        [-26 + 26 * (at + 0.05) / 0.7 for at in np.arange(0, 0.7, 0.1)], abs=1.5
    )
    assert levels[12:] == pytest.approx([0] * len(levels[12:]), abs=0.5)


@pytest.mark.parametrize("use_stems", [True, False])
def test_the_song_plays_in_a_music_clip_only_while_that_clip_is_silent(tmp_path, use_stems):
    """A concert from 2 to 12 s whose own sound fades out at 5 s and back in at 8.6 s."""
    time = np.arange(14 * RATE) / RATE
    heard = np.interp(time, [2, 2.01, 4.7, 5, 8.6, 8.9, 11.99, 12], [0, 1, 1, 0, 0, 1, 1, 0])
    video = _film(tmp_path, 0.1 * np.sin(2 * np.pi * 1500 * time) * heard)
    song, silence, mixed = (tmp_path / name for name in ("song.wav", "silence.wav", "mixed.mp4"))
    _write_audio(song, 0.05 * np.sin(2 * np.pi * 440 * time))
    _write_audio(silence, np.zeros_like(time))
    config = MixConfig(
        ducking=DuckingConfig(music_volume_db=0, usual_volume_db=0),
        normalize_audio=False,
        fade_in_seconds=0,
        fade_out_seconds=0,
        mute_windows=[(2.0, 12.0)],
    )
    if use_stems:
        mix_audio_with_4stem_ducking(video, silence, silence, silence, song, mixed, config=config)
    else:
        mix_audio_with_ducking(video, song, mixed, config)
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mixed)]
        + ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    )
    samples = np.frombuffer(pcm, dtype=np.float32)

    alone = _amplitude(samples, 440, 0.5, 1.5)

    def level(start: float, end: float) -> float:
        return 20 * np.log10(_amplitude(samples, 440, start, end) / alone)

    assert [level(*part) < -24 for part in ((2.1, 4.6), (9, 11.9))] == [True, True]
    # The song rises while the clip's sound fades, so it is all there once that has gone.
    assert level(5.1, 8.5) == pytest.approx(0, abs=0.5)
    assert level(12.8, 13.8) == pytest.approx(0, abs=0.5)


@pytest.mark.parametrize("mix", ["one song", "two stems", "four stems"])
def test_the_song_plays_until_the_last_moment_of_the_film(tmp_path, mix):
    """The compressor hears 0.3 s ahead: on FFmpeg 6 a mix that ends with the film's own sound
    ends before the last of the song has come out of it."""
    time = np.arange(6 * RATE) / RATE
    video = _film(tmp_path, np.zeros_like(time))
    song, silence, mixed = (tmp_path / name for name in ("song.wav", "silence.wav", "mixed.mp4"))
    _write_audio(song, 0.05 * np.sin(2 * np.pi * 440 * time))
    _write_audio(silence, np.zeros_like(time))
    config = MixConfig(
        ducking=DuckingConfig(music_volume_db=0, usual_volume_db=0),
        normalize_audio=False,
        fade_in_seconds=0,
        fade_out_seconds=0,
    )
    if mix == "one song":
        mix_audio_with_ducking(video, song, mixed, config)
    elif mix == "two stems":
        mix_audio_with_stem_ducking(video, silence, song, mixed, config=config)
    else:
        mix_audio_with_4stem_ducking(video, silence, silence, silence, song, mixed, config=config)
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mixed)]
        + ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    )
    samples = np.frombuffer(pcm, dtype=np.float32)

    before, last = (_amplitude(samples, 440, *part) for part in ((3, 4), (5.7, 5.95)))
    assert last == pytest.approx(before, rel=0.05)
    assert len(samples) / RATE == pytest.approx(6, abs=0.05)


@pytest.mark.parametrize("use_stems", [True, False])
def test_a_photo_between_two_clips_has_its_music_and_a_breath_between_words_does_not(
    tmp_path, use_stems
):
    """Speech at 1-3 s and 7-10 s, which pauses for 0.8 s at 8 s; a photo from 3 to 7 s."""
    time = np.arange(13 * RATE) / RATE
    speaking = ((time >= 1) & (time < 3)) | (
        (time >= 7) & (time < 10) & ~((time >= 8) & (time < 8.8))
    )
    voice = tmp_path / "voice.wav"
    _write_audio(voice, 0.3 * np.sin(2 * np.pi * 1500 * time) * speaking)
    video = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=32x32:r=10:d=13"]
        + ["-i", str(voice), "-c:v", "libx264", "-c:a", "aac", str(video)],
        check=True,
    )
    song = tmp_path / "song.wav"
    _write_audio(song, 0.05 * np.sin(2 * np.pi * 440 * time))
    config = MixConfig(
        ducking=DuckingConfig(music_volume_db=0, usual_volume_db=0),
        normalize_audio=False,
        fade_in_seconds=0,
        fade_out_seconds=0,
    )
    mixed = tmp_path / "mixed.mp4"
    if use_stems:
        silence = tmp_path / "silence.wav"
        _write_audio(silence, np.zeros_like(time))
        mix_audio_with_4stem_ducking(video, silence, silence, silence, song, mixed, config=config)
    else:
        mix_audio_with_ducking(video, song, mixed, config)
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(mixed)]
        + ["-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"]
    )
    samples = np.frombuffer(pcm, dtype=np.float32)

    alone = _amplitude(samples, 440, 0.1, 0.6)

    def level(start: float, end: float) -> float:
        return 20 * np.log10(_amplitude(samples, 440, start, end) / alone)

    assert level(3.6, 6.6) == pytest.approx(0, abs=1)
    assert level(8.1, 8.7) < -6
    assert level(7.1, 7.9) < -10
    assert level(11, 12.5) == pytest.approx(0, abs=1)


@pytest.mark.parametrize("use_stems", [True, False])
def test_shared_music_phase_mixes_generated_music(tmp_path, monkeypatch, use_stems):
    from unittest.mock import MagicMock

    from immich_memories.audio.music_generator_models import GeneratedMusic, MusicStems
    from immich_memories.config import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_settings import run_music_phase
    from tests.test_music_output_paths import _h264_output_plan

    time = np.arange(3 * RATE) / RATE
    silent, clip_music = tmp_path / "full.wav", tmp_path / "clip.wav"
    tone = tmp_path / "vocals.wav"
    _write_audio(silent, np.zeros_like(time))
    _write_audio(tone, 0.15 * np.sin(2 * np.pi * 440 * time))
    _write_audio(clip_music, 0.01 * np.sin(2 * np.pi * 1500 * time) * ((time >= 1) & (time < 2)))
    video = tmp_path / "video.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=32x32:r=10:d=3",
            "-i",
            str(clip_music),
            "-c:v",
            "libx264",
            "-x264-params",
            "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-c:a",
            "aac",
            "-shortest",
            str(video),
        ],
        check=True,
    )
    generated = (
        GeneratedMusic(silent, MusicStems(tone, drums=silent, bass=silent, other=silent))
        if use_stems
        else GeneratedMusic(tone)
    )
    # WHY: stands in for expensive model inference; FFmpeg still mixes and validates real files.
    monkeypatch.setattr(
        "immich_memories.generate_music.auto_generate_music", lambda *_a, **_k: generated
    )
    config = Config()
    config.ace_step.enabled = True
    # WHY: replace run-history writes; the real music phase still validates its output.
    tracker = MagicMock()
    outcome = run_music_phase(
        GenerationParams(clips=[], output_path=video, config=config),
        [],
        video,
        tmp_path,
        tracker,
        encoding_plan=_h264_output_plan(),
        mute_windows=[(1, 2)],
    )
    assert outcome.applied
    assert outcome.warning is None
    audio = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-",
        ],
    )
    samples = np.frombuffer(audio, dtype=np.float32)
    assert _amplitude(samples, 440, 0.5, 0.8) > 0.001
    assert _amplitude(samples, 440, 1.5, 1.8) < _amplitude(samples, 440, 0.5, 0.8) * 0.1


@pytest.mark.parametrize(
    ("mix", "tracks"),
    [
        (mix_audio_with_ducking, 1),
        (mix_audio_with_stem_ducking, 2),
        (mix_audio_with_4stem_ducking, 4),
    ],
)
def test_the_music_plays_to_the_last_second(tmp_path, mix, tracks):
    """FFmpeg 6 hands over the film's last three normalised seconds in one block."""
    song = tmp_path / "song.wav"
    _write_audio(song, 0.1 * np.sin(2 * np.pi * 440 * np.arange(6 * RATE) / RATE))
    video = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=32x32:r=10:d=6"]
        + ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-shortest"]
        + ["-c:v", "libx264", "-c:a", "aac", str(video)],
        check=True,
    )
    config = MixConfig(ducking=DuckingConfig(), fade_in_seconds=0, fade_out_seconds=0)
    output = mix(video, *[song] * tracks, tmp_path / "mixed.mp4", config=config)
    audio = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "f32le", "-ac", "1"]
        + ["-ar", str(RATE), "-"],
    )
    samples = np.frombuffer(audio, dtype=np.float32)
    middle = _amplitude(samples, 440, 2.0, 2.5)
    assert middle > 0.01
    assert _amplitude(samples, 440, 5.0, 5.5) == pytest.approx(middle, rel=0.1)


async def test_stems_receive_the_mastered_music(tmp_path):
    from immich_memories.audio.generators.base import GenerationResult
    from immich_memories.audio.music_generator_models import MusicStems, VideoTimeline
    from immich_memories.audio.music_pipeline import MusicPipeline
    from tests.test_music_pipeline import FakeGenerator

    time = np.arange(3 * RATE) / RATE
    raw = tmp_path / "quiet.wav"
    _write_audio(raw, 0.001 * np.sin(2 * np.pi * 440 * time))

    # WHY: model inference is expensive; the real mastering filter must feed the separator.
    class Generator(FakeGenerator):
        async def generate(self, request, progress_callback=None):
            return GenerationResult(audio_path=raw)

    class Separator:
        name = "test separator"

        async def is_available(self):
            return True

        async def separate_stems(self, audio_path, output_dir, progress_callback=None):
            return MusicStems(vocals=audio_path)

    async with MusicPipeline([Generator()], Separator()) as pipeline:
        result = await pipeline.generate_music_for_video(VideoTimeline(), tmp_path, num_versions=1)
    track = result.versions[0]
    assert track.stems is not None
    assert track.stems.vocals == track.full_mix
    import soundfile as sf

    samples, _ = sf.read(track.stems.vocals)
    assert np.sqrt(np.mean(samples**2)) > 0.01
